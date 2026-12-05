"""D-94: two general read tools over the ERP records.

`describe_data` says what can be asked. `query_data` answers one structured question: an entity,
filters, the fields wanted, an order, a page, and optionally a grouped count, sum, min, max or
average. The model decides what to ask. This module checks the request against the declared
fields, reads the ERP, and answers. It never writes, never returns a hidden field (credit, dues,
phone numbers), and never returns more than one short page."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, cast
from zoneinfo import ZoneInfo

from app.connectors.firestore import ErpConnector, Record
from app.engine.disambiguation import Candidate, ResolutionContext, resolve_entity
from app.engine.matching import split_area, tokens
from app.engine.seed import SEED_SESSION
from app.packs import ActionPack
from app.tool_models import DataAggregate, DataFilter, DescribeData, QueryData, QueryDataInput

IST = ZoneInfo("Asia/Kolkata")
ORDER_CAP = 500
ITEM_CAP = 10  # items shown per order
ABOVE = {"gt", "gte", "lt", "lte"}
type Kind = Literal["text", "number", "yes/no", "date", "choice", "details"]
type Row = dict[str, object]

# Words that name money owed, credit or contact details. Asking for one is refused, whatever the
# entity, so a new field can never leak because it was named differently.
RESTRICTED = frozenset(
    {
        "outstanding",
        "credit_limit",
        "credit",
        "overdue",
        "balance",
        "dues",
        "whatsapp",
        "phone",
        "mobile",
        "contact",
        "aliases",
        "language",
    }
)
RESTRICTED_TEXT = (
    "Credit limits, balances, dues and phone numbers are not shared in this app. Say you "
    "cannot share them; do not guess a figure."
)
CHOICES = {
    "retailers.status": ("active", "on_hold"),
    "orders.status": (
        "pending_approval",
        "confirmed",
        "rejected",
        "undone",
        "delivered",
        "delivery_failed",
    ),
    "products.status": ("active", "discontinued"),
    "products.unit": ("bag", "case", "carton"),
}


class QueryError(Exception):
    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


@dataclass(frozen=True)
class Field:
    name: str
    kind: Kind
    doc: str
    spoken: bool = False  # `like` takes the name as said aloud
    groupable: bool = False
    default: bool = False  # part of the answer when `select` is left out
    sortable: bool = True


@dataclass(frozen=True)
class Entity:
    name: str
    doc: str
    fields: tuple[Field, ...]
    order: str  # the default order: "field" or "-field"

    def field(self, name: str) -> Field | None:
        return next((field for field in self.fields if field.name == name), None)


ENTITIES = (
    Entity(
        "retailers",
        "Shops the distributor sells to. One row per retailer.",
        (
            Field("customer_id", "text", "ID such as C-001.", default=False),
            Field("name", "text", "Shop name.", spoken=True, default=True),
            Field(
                "area",
                "text",
                "Area or locality, e.g. SV Road.",
                spoken=True,
                groupable=True,
                default=True,
            ),
            Field("address", "text", "Street address.", default=True),
            Field("route", "number", "Route number the retailer belongs to.", groupable=True),
            Field("status", "choice", "active or on_hold.", groupable=True, default=True),
            Field("on_route_today", "yes/no", "On this rep's route today."),
            Field(
                "handled_today",
                "yes/no",
                "The rep has an order for them today that is not rejected or undone.",
            ),
            Field("order_count", "number", "How many orders are on record for them."),
            Field("last_order_at", "date", "When their latest order was placed (India time)."),
            Field(
                "last_order",
                "details",
                "Their latest order: id, status, total, time and items.",
                sortable=False,
            ),
        ),
        "name",
    ),
    Entity(
        "orders",
        "Orders on record, newest first. Includes rejected and undone ones: filter status "
        "confirmed for booked orders.",
        (
            Field("order_id", "text", "ID such as A-1042.", default=True),
            Field("customer_id", "text", "Retailer ID."),
            Field("retailer", "text", "Retailer name.", spoken=True, groupable=True, default=True),
            Field("status", "choice", "Order status.", groupable=True, default=True),
            Field("total", "number", "Order value in rupees.", default=True),
            Field("placed_at", "date", "When it was placed (India time).", default=True),
            Field("items", "details", "Items: name, qty, unit.", sortable=False),
        ),
        "-placed_at",
    ),
    Entity(
        "products",
        "Products the distributor sells. One row per product.",
        (
            Field("sku_id", "text", "ID such as SKU-ATTA-10."),
            Field("name", "text", "Product name.", spoken=True, default=True),
            Field("unit", "choice", "bag, case or carton.", groupable=True, default=True),
            Field("price", "number", "Price per unit in rupees.", default=True),
            Field("stock", "number", "Units in the warehouse."),
            Field(
                "available", "number", "Units available now (stock minus reserved).", default=True
            ),
            Field("status", "choice", "active or discontinued.", groupable=True, default=True),
        ),
        "name",
    ),
)
BY_NAME = {entity.name: entity for entity in ENTITIES}
OPS: dict[Kind, tuple[str, ...]] = {
    "text": ("eq", "ne", "in", "contains"),
    "number": ("eq", "ne", "in", "gt", "gte", "lt", "lte"),
    "yes/no": ("eq", "ne"),
    "date": ("eq", "gt", "gte", "lt", "lte"),
    "choice": ("eq", "ne", "in"),
    "details": (),
}
ORDER_FIELDS = {"handled_today", "order_count", "last_order_at", "last_order"}


def ops_for(entity: Entity, field: Field) -> tuple[str, ...]:
    return (*OPS[field.kind], "like") if field.spoken else OPS[field.kind]


def describe(entity: str | None) -> DescribeData:
    if entity is not None and entity not in BY_NAME:
        raise QueryError(f"No entity '{entity}'. Entities: {', '.join(BY_NAME)}.")
    chosen = [BY_NAME[entity]] if entity else list(ENTITIES)
    return DescribeData(
        entities=[
            {
                "name": item.name,
                "description": item.doc,
                "fields": [
                    {
                        "name": field.name,
                        "type": field.kind,
                        "description": field.doc,
                        "filter_ops": list(ops_for(item, field)),
                    }
                    for field in item.fields
                ],
            }
            for item in chosen
        ],
        restricted=RESTRICTED_TEXT,
    )


def schema_summary() -> str:
    """The same registry, as the few lines the model's prompt carries."""
    lines = []
    for entity in ENTITIES:
        fields = ", ".join(f"{field.name}{'*' if field.spoken else ''}" for field in entity.fields)
        lines.append(f"- {entity.name}: {fields}")
    return "\n".join(lines)


# ---- reading the ERP ----------------------------------------------------------------------------


def _day_start(now: datetime) -> datetime:
    local = now.astimezone(IST)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_when(raw: str, now: datetime) -> tuple[datetime, bool]:
    """A moment, and whether it was a whole day. 'today', 'yesterday', 2026-12-01, or a time."""
    word = raw.strip().lower()
    today = _day_start(now)
    if word == "today":
        return today, True
    if word == "yesterday":
        return today - timedelta(days=1), True
    try:
        if len(word) == 10:
            day = date.fromisoformat(word)
            if not 1990 <= day.year <= 2100:
                raise QueryError(f"'{raw}' is outside the years 1990 to 2100.")
            return datetime(day.year, day.month, day.day, tzinfo=IST), True
        moment = datetime.fromisoformat(raw.strip())
    except (ValueError, OverflowError):
        raise QueryError(
            f"'{raw}' is not a date. Use today, yesterday, a date like 2026-12-01, "
            "or a date and time."
        ) from None
    moment = moment if moment.tzinfo else moment.replace(tzinfo=IST)
    if not 1990 <= moment.year <= 2100:
        raise QueryError(f"'{raw}' is outside the years 1990 to 2100.")
    return moment, False


class Reader:
    """One query's view of the ERP. Orders are read only when the question needs them."""

    def __init__(self, erp: ErpConnector, pack: ActionPack, now: datetime, route: int | None):
        self.erp, self.pack, self.now, self.route = erp, pack, now, route
        self.notes: list[str] = []
        self.ambiguous = False
        self._customers: list[Record] | None = None
        self._skus: dict[str, Record] | None = None
        self._orders: list[Record] | None = None

    @property
    def customers(self) -> list[Record]:
        if self._customers is None:
            self._customers = self.erp.list_customers()
        return self._customers

    @property
    def skus(self) -> dict[str, Record]:
        if self._skus is None:
            self._skus = {str(sku["sku_id"]): sku for sku in self.erp.list_skus()}
        return self._skus

    @property
    def orders(self) -> list[Record]:
        if self._orders is None:
            self._orders = sorted(
                self.erp.list_orders(ORDER_CAP), key=lambda o: o["created_at"], reverse=True
            )
            if len(self._orders) >= ORDER_CAP:
                self.notes.append(f"Only the latest {ORDER_CAP} orders were read.")
        return self._orders

    def items(self, order: Record) -> list[Row]:
        catalog = self.skus
        out = []
        for line in cast(list[Record], order.get("lines") or [])[:ITEM_CAP]:
            sku = catalog.get(str(line.get("sku_id")), {})
            out.append(
                {
                    "name": line.get("name") or sku.get("name") or line.get("sku_id"),
                    "qty": int(line["qty"]),
                    "unit": line.get("unit") or sku.get("unit"),
                }
            )
        return out

    # -- entity rows --

    def retailer_rows(self, needs_orders: bool) -> list[Row]:
        since = _day_start(self.now).astimezone(UTC)
        by_customer: dict[str, list[Record]] = defaultdict(list)
        if needs_orders:
            for order in self.orders:
                by_customer[str(order["customer_id"])].append(order)
        rows = []
        for record in self.customers:
            customer_id = str(record["customer_id"])
            mine = by_customer.get(customer_id, [])
            latest = mine[0] if mine else None
            rows.append(
                {
                    "customer_id": customer_id,
                    "name": str(record["name"]),
                    "area": str(record.get("area") or ""),
                    "address": str(record.get("address") or ""),
                    "route": record.get("route"),
                    "status": str(record.get("status", "active")),
                    "on_route_today": record.get("route") == self.route,
                    "handled_today": any(
                        o["created_at"] >= since
                        and o["status"] not in ("rejected", "undone")
                        and o.get("session_id") != SEED_SESSION
                        for o in mine
                    ),
                    "order_count": len(mine),
                    "last_order_at": latest["created_at"] if latest else None,
                    "last_order": self.last_order(latest) if latest else None,
                }
            )
        return rows

    def last_order(self, order: Record) -> Row:
        return {
            "order_id": str(order["order_id"]),
            "status": str(order["status"]),
            "total": int(order["total"]),
            "placed_at": order["created_at"].astimezone(IST).isoformat(),
            "items": self.items(order),
        }

    def order_rows(self) -> list[Row]:
        names = {str(c["customer_id"]): str(c["name"]) for c in self.customers}
        return [
            {
                "order_id": str(order["order_id"]),
                "customer_id": str(order["customer_id"]),
                "retailer": names.get(str(order["customer_id"]), str(order["customer_id"])),
                "status": str(order["status"]),
                "total": int(order["total"]),
                "placed_at": order["created_at"],
                "items": self.items(order),
            }
            for order in self.orders
        ]

    def product_rows(self) -> list[Row]:
        return [
            {
                "sku_id": sku_id,
                "name": str(sku["name"]),
                "unit": str(sku["unit"]),
                "price": int(sku["price"]),
                "stock": int(sku["stock"]),
                "available": int(sku["stock"]) - int(sku.get("reserved", 0)),
                "status": str(sku.get("status", "active")),
            }
            for sku_id, sku in self.skus.items()
        ]

    # -- spoken names --

    def retailer_ids(self, spoken: str) -> set[str]:
        """Retailers a spoken name fits. Several fits are flagged, never picked between."""
        found = resolve_entity(
            self.pack,
            "customer",
            spoken,
            [Candidate.from_catalog(row, "customer_id") for row in self.customers],
            ResolutionContext(),
        )
        if not found.ranked:
            return set()
        if found.decision == "proceed":
            return {found.ranked[0].candidate.id}
        # Not a clear single match: show what fits, but never let the answer pick for the rep.
        self.ambiguous = True
        self.notes.append(
            f"'{spoken}' is not a clear match. Ask the rep which retailer before answering."
        )
        return {row.candidate.id for row in found.ranked[:10]}

    def area_name(self, spoken: str) -> str | None:
        areas = sorted({str(row["area"]) for row in self.customers if row.get("area")})
        area, _ = split_area(self.pack, tokens(spoken), areas, name_needed=False)
        if area is None:
            self.notes.append("No such area. Known areas: " + ", ".join(areas[:8]) + ".")
        return area

    def product_ids(self, spoken: str) -> set[str]:
        catalog = self.skus
        found = resolve_entity(
            self.pack,
            "sku",
            spoken,
            [Candidate.from_catalog(sku, "sku_id") for sku in catalog.values()],
            ResolutionContext(),
        )
        if found.decision == "proceed" and found.ranked:
            return {found.ranked[0].candidate.id}
        # Sounding alike is loose ("atta" also sounds like "tea"): when some products contain
        # every word said, those are the ones meant.
        words = tokens(spoken)
        containing = [
            row
            for row in found.ranked
            if all(
                any(
                    word in text.casefold() for text in (row.candidate.name, *row.candidate.aliases)
                )
                for word in words
            )
        ]
        return {row.candidate.id for row in (containing or found.ranked)[:5]}


# ---- checking the request -----------------------------------------------------------------------


def _field(entity: Entity, name: str) -> Field:
    if name.lower() in RESTRICTED:
        raise QueryError(f"'{name}' is not shared here.", RESTRICTED_TEXT)
    field = entity.field(name)
    if field is None:
        raise QueryError(
            f"No field '{name}' in {entity.name}.",
            "Fields: " + ", ".join(item.name for item in entity.fields) + ".",
        )
    return field


def _value(entity: Entity, field: Field, raw: str, now: datetime) -> object:
    match field.kind:
        case "number":
            try:
                return int(raw.strip())
            except ValueError:
                raise QueryError(f"{field.name} needs a whole number, not '{raw}'.") from None
        case "yes/no":
            word = raw.strip().lower()
            if word not in ("true", "false", "yes", "no"):
                raise QueryError(f"{field.name} is true or false, not '{raw}'.")
            return word in ("true", "yes")
        case "date":
            return parse_when(raw, now)
        case "choice":
            word = raw.strip().lower()
            allowed = CHOICES.get(f"{entity.name}.{field.name}", ())
            if allowed and word not in allowed:
                raise QueryError(f"{field.name} is one of: {', '.join(allowed)}.")
            return word
        case _:
            return raw.strip().casefold()


def _compare(have: object, op: str, want: object, field: Field) -> bool:
    if have is None:
        return op == "ne"
    if field.kind == "date":
        moment, whole_day = cast(tuple[datetime, bool], want)
        stamp = cast(datetime, have)
        end = moment + timedelta(days=1) if whole_day else moment
        return {
            "eq": moment <= stamp < end if whole_day else stamp == moment,
            "gt": stamp >= end if whole_day else stamp > moment,
            "gte": stamp >= moment,
            "lt": stamp < moment,
            "lte": stamp < end if whole_day else stamp <= moment,
        }[op]
    if field.kind in ("text", "choice"):
        have = str(have).casefold()
    match op:
        case "eq":
            return have == want
        case "ne":
            return have != want
        case "in":
            return have in cast(list[object], want)
        case "contains":
            return str(want) in str(have)
        case "gt":
            return have > want  # type: ignore[operator]
        case "gte":
            return have >= want  # type: ignore[operator]
        case "lt":
            return have < want  # type: ignore[operator]
        case _:
            return have <= want  # type: ignore[operator]


def _predicate(reader: Reader, entity: Entity, filt: DataFilter) -> Callable[[Row], bool]:
    field = _field(entity, filt.field)
    if filt.op not in ops_for(entity, field):
        raise QueryError(
            f"{field.name} cannot be filtered with '{filt.op}'.",
            f"Use: {', '.join(ops_for(entity, field)) or 'select it only'}.",
        )
    if filt.op == "in":
        raw_values = filt.values or ([filt.value] if filt.value is not None else [])
        if not raw_values:
            raise QueryError("'in' needs values, a short list of options.")
        want: object = [_value(entity, field, raw, reader.now) for raw in raw_values]
    else:
        if filt.value is None:
            raise QueryError(f"'{filt.op}' on {field.name} needs a value.")
        if filt.op == "like":
            return _spoken(reader, entity, field, filt.value)
        want = _value(entity, field, filt.value, reader.now)
    return lambda row: _compare(row.get(field.name), filt.op, want, field)


def _spoken(reader: Reader, entity: Entity, field: Field, spoken: str) -> Callable[[Row], bool]:
    if field.name == "area":
        area = reader.area_name(spoken)
        return lambda row: area is not None and row["area"] == area
    if entity.name == "products":
        skus = reader.product_ids(spoken)
        return lambda row: row["sku_id"] in skus
    ids = reader.retailer_ids(spoken)
    return lambda row: str(row["customer_id"]) in ids


def _sort(rows: list[Row], keys: list[tuple[str, bool]]) -> None:
    for name, descending in reversed(keys):
        rows.sort(
            key=lambda row, name=name, d=descending: (
                (row.get(name) is not None, row.get(name))
                if d
                else (row.get(name) is None, row.get(name))
            ),
            reverse=descending,
        )


def _out(value: object) -> object:
    if isinstance(value, datetime):
        return value.astimezone(IST).isoformat()
    return value


def agg_name(spec: DataAggregate) -> str:
    return spec.name or (spec.fn if spec.field is None else f"{spec.fn}_{spec.field}")


def _aggregate_check(entity: Entity, spec: DataAggregate) -> None:
    """The field and its kind, checked before any read so a refusal never depends on the data."""
    if spec.field is None:
        return
    field = _field(entity, spec.field)
    allowed = ("number",) if spec.fn in ("sum", "avg") else ("number", "date")
    if spec.fn != "count" and field.kind not in allowed:
        raise QueryError(f"{spec.fn} cannot be used on {field.name} ({field.kind}).")


def _aggregate(rows: list[Row], spec: DataAggregate, entity: Entity) -> tuple[str, object]:
    field = _field(entity, spec.field) if spec.field else None
    name = agg_name(spec)
    if spec.fn == "count":
        if field is None:
            return name, len(rows)
        return name, sum(1 for row in rows if row.get(field.name) is not None)
    if field is None:
        raise QueryError(f"{spec.fn} needs a field.")
    allowed = ("number",) if spec.fn in ("sum", "avg") else ("number", "date")
    if field.kind not in allowed:
        raise QueryError(f"{spec.fn} cannot be used on {field.name} ({field.kind}).")
    values = [row[field.name] for row in rows if row.get(field.name) is not None]
    if not values:
        return name, None
    if spec.fn == "sum":
        return name, sum(cast(list[int], values))
    if spec.fn == "avg":
        return name, round(sum(cast(list[int], values)) / len(values))
    return name, _out(min(values) if spec.fn == "min" else max(values))  # type: ignore[type-var]


def run(
    asked: QueryDataInput,
    *,
    erp: ErpConnector,
    pack: ActionPack,
    now: datetime,
    route: int | None,
) -> QueryData:
    entity = BY_NAME.get(asked.entity)
    if entity is None:
        raise QueryError(f"No entity '{asked.entity}'. Entities: {', '.join(BY_NAME)}.")
    reader = Reader(erp, pack, now, route)

    # Check every field named, before any read.
    filters = [_predicate(reader, entity, item) for item in asked.where]
    selected = [_field(entity, name) for name in asked.select]
    if any(field.kind == "details" for field in selected) and (asked.aggregate or asked.group_by):
        raise QueryError("Details fields cannot be combined with group_by or aggregate.")
    group = _field(entity, asked.group_by) if asked.group_by else None
    if group is not None and not group.groupable:
        raise QueryError(
            f"Cannot group by {group.name}.",
            "Group by: " + ", ".join(f.name for f in entity.fields if f.groupable) + ".",
        )
    taken = {group.name} if group else set()
    for spec in asked.aggregate:
        if spec.fn != "count" and spec.field is None:
            raise QueryError(f"{spec.fn} needs a field.")
        _aggregate_check(entity, spec)
        name = agg_name(spec)
        if name.lower() in RESTRICTED:
            raise QueryError(f"'{name}' is not shared here.", RESTRICTED_TEXT)
        if name in taken:
            raise QueryError(f"The name '{name}' is used twice.", "Give each result its own name.")
        taken.add(name)
    aggregated = bool(asked.aggregate or group)
    aggregates = asked.aggregate or ([DataAggregate(fn="count")] if group else [])
    ordering = [(item.field, item.dir == "desc") for item in asked.order_by]
    if not aggregated:
        for name, _ in ordering:
            if not _field(entity, name).sortable:
                raise QueryError(f"Cannot order by {name}.")
    used = {item.field for item in asked.where} | set(asked.select)
    used |= {name for name, _ in ordering} | ({group.name} if group else set())
    used |= {spec.field for spec in aggregates if spec.field}
    needs_orders = bool(used & ORDER_FIELDS)

    if entity.name == "retailers":
        rows = reader.retailer_rows(needs_orders)
    elif entity.name == "orders":
        rows = reader.order_rows()
    else:
        rows = reader.product_rows()
    rows = [row for row in rows if all(keep(row) for keep in filters)]

    if aggregated:
        return _grouped(reader, entity, rows, group, aggregates, ordering, asked)

    keys = ordering or [(entity.order.lstrip("-"), entity.order.startswith("-"))]
    _sort(rows, keys)
    wanted = selected or [field for field in entity.fields if field.default]
    page = rows[asked.offset : asked.offset + asked.limit]
    return QueryData(
        entity=entity.name,
        rows=[{field.name: _out(row[field.name]) for field in wanted} for row in page],
        total=len(rows),
        has_more=asked.offset + asked.limit < len(rows),
        ambiguous=reader.ambiguous,
        note=" ".join(reader.notes) or None,
    )


def _grouped(
    reader: Reader,
    entity: Entity,
    rows: list[Row],
    group: Field | None,
    aggregates: list[DataAggregate],
    ordering: list[tuple[str, bool]],
    asked: QueryDataInput,
) -> QueryData:
    buckets: dict[object, list[Row]] = defaultdict(list)
    for row in rows:
        buckets[row.get(group.name) if group else None].append(row)
    groups: list[Row] = []
    for key, members in buckets.items():
        out: Row = {group.name: key} if group else {}
        for spec in aggregates:
            name, value = _aggregate(members, spec, entity)
            out[name] = value
        groups.append(out)
    if not rows and group is None:
        groups = [
            {
                _aggregate([], spec, entity)[0]: _aggregate([], spec, entity)[1]
                for spec in aggregates
            }
        ]
    known = ([group.name] if group else []) + [agg_name(spec) for spec in aggregates]
    for name, _ in ordering:
        if name.lower() in RESTRICTED:
            raise QueryError(f"'{name}' is not shared here.", RESTRICTED_TEXT)
        if name not in known:
            raise QueryError(f"Cannot order by {name} here.", "Order by: " + ", ".join(known) + ".")
    if group is not None:
        _sort(groups, ordering or [(group.name, False)])
    elif ordering:
        _sort(groups, ordering)
    page = groups[asked.offset : asked.offset + asked.limit]
    return QueryData(
        entity=entity.name,
        rows=[],
        groups=[{key: _out(value) for key, value in row.items()} for row in page],
        total=len(groups),
        has_more=asked.offset + asked.limit < len(groups),
        ambiguous=reader.ambiguous,
        note=" ".join(reader.notes) or None,
    )
