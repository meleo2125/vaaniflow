"""Typed arguments and results for the frozen tool declarations."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

type PositiveInt = Annotated[int, Field(gt=0)]
type NonNegativeInt = Annotated[int, Field(ge=0)]
type ApprovalReason = Literal["CREDIT_LIMIT_EXCEEDED", "ORDER_VALUE_HIGH", "QTY_ANOMALY"]
type Unit = Literal["bag", "case", "carton"]
type OrderStatus = Literal[
    "pending_approval", "confirmed", "rejected", "undone", "delivered", "delivery_failed"
]
type ApprovalStatus = Literal["pending", "approved", "rejected"]
type DraftState = Literal[
    "collecting",
    "validated",
    "awaiting_approval",
    "approved",
    "readback_pending",
    "committed",
    "cancelled",
]


class ToolModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


def _is_none(value: object) -> bool:
    return value is None


class ToolInput(ToolModel):
    @field_validator("*", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit optional arguments instead of passing null")
        return value


class QueryInput(ToolInput):
    query: str


LIST_PAGE_DEFAULT = 5
LIST_PAGE_MAX = 10


class ListCustomersInput(ToolInput):
    limit: Annotated[int, Field(ge=1, le=LIST_PAGE_MAX)] = LIST_PAGE_DEFAULT
    offset: NonNegativeInt = 0


class AreaPendingInput(ToolInput):
    area: Annotated[str, Field(min_length=1, max_length=60)]


class DescribeDataInput(ToolInput):
    entity: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


def _spoken_text(value: object) -> object:
    """A model may send 5 or true for a value the schema calls text; keep it as text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return value


class DataFilter(ToolInput):
    field: str
    op: Literal["eq", "ne", "in", "gt", "gte", "lt", "lte", "contains", "like"]
    value: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    values: list[str] | SkipJsonSchema[None] = Field(
        default=None, max_length=10, exclude_if=_is_none
    )

    @field_validator("value", mode="before")
    @classmethod
    def value_as_text(cls, value: object) -> object:
        return _spoken_text(value)

    @field_validator("values", mode="before")
    @classmethod
    def values_as_text(cls, value: object) -> object:
        return [_spoken_text(item) for item in value] if isinstance(value, list) else value


class DataOrder(ToolInput):
    field: str
    dir: Literal["asc", "desc"] = "asc"


class DataAggregate(ToolInput):
    fn: Literal["count", "sum", "min", "max", "avg"]
    field: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    name: str | SkipJsonSchema[None] = Field(
        default=None, pattern=r"^[a-z][a-z0-9_]{0,29}$", exclude_if=_is_none
    )


class QueryDataInput(ToolInput):
    entity: str
    where: Annotated[list[DataFilter], Field(max_length=6)] = Field(default_factory=list)
    select: Annotated[list[str], Field(max_length=12)] = Field(default_factory=list)
    order_by: Annotated[list[DataOrder], Field(max_length=3)] = Field(default_factory=list)
    limit: Annotated[int, Field(ge=1, le=LIST_PAGE_MAX)] = LIST_PAGE_DEFAULT
    offset: NonNegativeInt = 0
    group_by: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    aggregate: Annotated[list[DataAggregate], Field(max_length=4)] = Field(default_factory=list)


class CustomerInput(ToolInput):
    customer_id: str


class OrderInput(ToolInput):
    order_id: str


class ApprovalInput(ToolInput):
    approval_id: str


class DraftLineInput(ToolInput):
    sku_id: str
    qty: PositiveInt


class UpsertDraftInput(CustomerInput):
    lines: Annotated[list[DraftLineInput], Field(min_length=1)]


class DraftOrderInput(UpsertDraftInput):
    """The whole order: an existing retailer id and existing product ids with whole quantities."""


class EditDraftLineInput(ToolInput):
    sku_id: str
    qty: NonNegativeInt


class RequestApprovalInput(ToolInput):
    reason_code: ApprovalReason


class EntityRefInput(ToolInput):
    """A spoken name to resolve, or an ID the model proposes together with the words it heard."""

    query: str | SkipJsonSchema[None] = Field(default=None, min_length=1, exclude_if=_is_none)
    id: str | SkipJsonSchema[None] = Field(default=None, min_length=1, exclude_if=_is_none)
    heard: str | SkipJsonSchema[None] = Field(default=None, min_length=1, exclude_if=_is_none)

    @model_validator(mode="after")
    def need_query_or_id_with_heard(self) -> "EntityRefInput":
        if self.query is None and (self.id is None or self.heard is None):
            raise ValueError("Send a query, or an id together with the words heard")
        return self


class UpdateItemInput(ToolInput):
    line: str | SkipJsonSchema[None] = Field(default=None, min_length=1, exclude_if=_is_none)
    sku: EntityRefInput | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    qty: NonNegativeInt | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    unit: Unit | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    remove: bool | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    # How the model worked out a quantity the rep did not say as a count (D-79): one line of
    # ASCII arithmetic. The engine checks the numbers and the sum; it never repeats this text.
    basis: str | SkipJsonSchema[None] = Field(
        default=None,
        min_length=1,
        max_length=60,
        pattern=r"^[A-Za-z0-9 ./×÷*+-]{1,60}$",
        exclude_if=_is_none,
    )

    @model_validator(mode="after")
    def need_something_to_change(self) -> "UpdateItemInput":
        if self.remove is not None and self.line is None and self.sku is None:
            raise ValueError("Name the line or product to remove")
        if self.line is None and self.sku is None and self.qty is None and self.unit is None:
            raise ValueError("An item needs a line, a product, a quantity or a unit")
        return self


class UpdateOrderInput(ToolInput):
    customer: EntityRefInput | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    items: Annotated[list[UpdateItemInput], Field(min_length=1)] | SkipJsonSchema[None] = Field(
        default=None, exclude_if=_is_none
    )


class ConfirmOrderInput(ToolInput):
    rep_confirmed: bool


class UndoOrderInput(ToolInput):
    order_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class FindDeliveryInput(ToolInput):
    order_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    customer_query: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class ShortLine(ToolInput):
    sku_id: str
    qty_delivered: NonNegativeInt


class ConfirmDeliveryInput(OrderInput):
    short_lines: list[ShortLine] | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    note: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class RecordCodInput(OrderInput):
    amount: PositiveInt
    mode: Literal["cash", "upi"]


class ReportDeliveryExceptionInput(OrderInput):
    reason: Literal["absent", "damaged", "refused", "short"]
    note: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class RescheduleDeliveryInput(OrderInput):
    when: Literal["today_later", "tomorrow", "day_after"]


class RejectInput(ApprovalInput):
    reason: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class ToolData(ToolModel):
    next: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)

    @field_validator("next", mode="before")
    @classmethod
    def reject_null_instruction(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit next when there is no instruction")
        return value


class OpenToolData(ToolData):
    """Errors and tools whose payload fields are unspecified by the contract."""

    model_config = ConfigDict(extra="allow")


class CustomerMatch(ToolModel):
    customer_id: str
    name: str
    route: int
    score: float
    on_route_today: bool


class SkuMatch(ToolModel):
    sku_id: str
    name: str
    unit: Unit
    price: int
    score: float


class FindCustomerData(ToolData):
    matches: list[CustomerMatch]
    needs_disambiguation: bool


class FindSkuData(ToolData):
    matches: list[SkuMatch]
    needs_disambiguation: bool


class OrderLine(ToolModel):
    sku_id: str
    name: str
    qty: PositiveInt
    unit: Unit
    price: int
    line_total: int


class DraftData(ToolData):
    draft_id: str
    version: int
    state: DraftState
    lines: list[OrderLine]
    total: int


class DraftTotals(ToolModel):
    order_total: int


class DraftCredit(ToolModel):
    limit: int
    outstanding: int
    projected: int


class ValidationIssue(ToolModel):
    code: str
    tier: Literal["T0", "T1", "T2", "T3"]
    message: str
    sku_id: str | None = Field(default=None, exclude_if=_is_none)
    substitute_sku_id: str | None = Field(default=None, exclude_if=_is_none)


class ValidateDraftData(ToolData):
    state: DraftState
    totals: DraftTotals
    credit: DraftCredit
    issues: list[ValidationIssue]
    low_confidence_slots: list[object]
    requires_approval: bool
    blocked: bool


class RetailerRow(ToolModel):
    customer_id: str
    name: str
    on_route_today: bool
    status: str


class ListCustomersData(ToolData):
    customers: list[RetailerRow]
    total: int
    has_more: bool


class PendingRetailer(ToolModel):
    customer_id: str
    name: str
    address: str
    status: str


class AreaPendingData(ToolData):
    area: str
    pending: list[PendingRetailer]
    handled_today: list[str]
    total_pending: int


class DescribeData(ToolData):
    entities: list[dict[str, object]]
    restricted: str


class QueryData(ToolData):
    entity: str
    rows: list[dict[str, object]]
    total: int
    has_more: bool
    ambiguous: bool
    groups: list[dict[str, object]] | SkipJsonSchema[None] = Field(
        default=None, exclude_if=_is_none
    )
    note: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class StockRow(ToolModel):
    sku_id: str
    name: str
    unit: Unit
    available: int
    price: int
    status: str


class StockCheckData(ToolData):
    matches: list[StockRow]


class OrderRow(ToolModel):
    order_id: str
    status: OrderStatus
    total: int
    placed_at: str


class RecentOrdersData(ToolData):
    customer_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    name: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    orders: list[OrderRow]


class SlateCustomer(ToolModel):
    customer_id: str
    name: str


class SlateLine(ToolModel):
    line: str
    sku_id: str | None = Field(default=None, exclude_if=_is_none)
    name: str | None = Field(default=None, exclude_if=_is_none)
    qty: int | None = Field(default=None, exclude_if=_is_none)
    unit: Unit | None = Field(default=None, exclude_if=_is_none)
    price: int | None = Field(default=None, exclude_if=_is_none)
    line_total: int | None = Field(default=None, exclude_if=_is_none)
    basis: str | None = Field(default=None, exclude_if=_is_none)
    status: Literal["ok", "missing_qty", "ambiguous", "not_found", "unbound_qty"]


class Ambiguity(ToolModel):
    slot: str
    options: list[str]


class UpdateOrderData(ToolData):
    draft_id: str
    version: int
    state: DraftState
    customer: SlateCustomer | None = Field(default=None, exclude_if=_is_none)
    lines: list[SlateLine]
    total: int
    missing: list[str]
    ambiguous: list[Ambiguity]
    credit: DraftCredit | None = Field(default=None, exclude_if=_is_none)
    issues: list[ValidationIssue] | None = Field(default=None, exclude_if=_is_none)
    low_confidence_slots: list[object] | None = Field(default=None, exclude_if=_is_none)
    requires_approval: bool | None = Field(default=None, exclude_if=_is_none)
    blocked: bool | None = Field(default=None, exclude_if=_is_none)
    speak: str | None = Field(default=None, exclude_if=_is_none)


class DraftOrderData(ToolData):
    draft_id: str
    version: int
    state: DraftState
    customer: SlateCustomer
    lines: list[OrderLine]
    total: int
    credit: DraftCredit | None = Field(default=None, exclude_if=_is_none)
    issues: list[ValidationIssue]
    requires_approval: bool
    blocked: bool
    speak: str | None = Field(default=None, exclude_if=_is_none)
    notes: list[str] | None = Field(default=None, exclude_if=_is_none)
    # Products whose quantity is far from the retailer's usual: ask the rep to confirm it first.
    confirm_quantity: list[str] | None = Field(default=None, exclude_if=_is_none)


class RequestApprovalData(ToolData):
    approval_id: str
    status: ApprovalStatus
    sent_via: Literal["whatsapp", "erp"]


class ReadbackData(ToolData):
    draft_id: str
    version: int
    speak: str


class ConfirmOrderData(ToolData):
    order_id: str
    status: OrderStatus
    total: int


class UndoOrderData(ToolData):
    order_id: str
    status: Literal["undone"]


class OrderStatusData(ToolData):
    order_id: str
    status: OrderStatus
    approval: ApprovalStatus | None


class ResultEnvelope(ToolModel):
    code: str
    message: str


class ToolSuccess[DataT: ToolData](ResultEnvelope):
    ok: Literal[True]
    data: DataT


class ToolFailure(ResultEnvelope):
    ok: Literal[False]
    data: OpenToolData


type ToolResult[DataT: ToolData] = Annotated[
    ToolSuccess[DataT] | ToolFailure, Field(discriminator="ok")
]


class PendingApprovalRow(ToolModel):
    approval_id: str
    order_id: str
    customer_id: str
    customer_name: str
    reason_code: str
    order_total: int | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    requested_at: str


class PendingApprovalsData(ToolData):
    approvals: list[PendingApprovalRow]
    total: int


class StoredOrderLine(ToolModel):
    """A line as stored. Seed orders carry no name or unit, so those are optional here."""

    sku_id: str
    qty: int
    price: int
    line_total: int
    name: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)
    unit: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class GetOrderData(ToolData):
    order_id: str
    customer_id: str
    customer_name: str
    status: OrderStatus
    total: int
    lines: list[StoredOrderLine]
    placed_at: str
    approval_id: str | SkipJsonSchema[None] = Field(default=None, exclude_if=_is_none)


class CreditExposureData(ToolData):
    customer_id: str
    name: str
    status: str
    credit_limit: int
    outstanding: int
    available: int
    overdue: int


TOOL_MODELS: dict[str, tuple[type[ToolInput], object]] = {
    "find_customer": (QueryInput, ToolResult[FindCustomerData]),
    "find_sku": (QueryInput, ToolResult[FindSkuData]),
    "list_customers": (ListCustomersInput, ToolResult[ListCustomersData]),
    "area_pending": (AreaPendingInput, ToolResult[AreaPendingData]),
    "describe_data": (DescribeDataInput, ToolResult[DescribeData]),
    "query_data": (QueryDataInput, ToolResult[QueryData]),
    "stock_check": (QueryInput, ToolResult[StockCheckData]),
    "recent_orders": (QueryInput, ToolResult[RecentOrdersData]),
    "draft_order": (DraftOrderInput, ToolResult[DraftOrderData]),
    "upsert_draft": (UpsertDraftInput, ToolResult[DraftData]),
    "edit_draft_line": (EditDraftLineInput, ToolResult[DraftData]),
    "update_order": (UpdateOrderInput, ToolResult[UpdateOrderData]),
    "validate_draft": (ToolInput, ToolResult[ValidateDraftData]),
    "request_approval": (RequestApprovalInput, ToolResult[RequestApprovalData]),
    "readback": (ToolInput, ToolResult[ReadbackData]),
    "confirm_order": (ConfirmOrderInput, ToolResult[ConfirmOrderData]),
    "undo_order": (UndoOrderInput, ToolResult[UndoOrderData]),
    "get_order_status": (OrderInput, ToolResult[OrderStatusData]),
    "find_delivery": (FindDeliveryInput, ToolResult[OpenToolData]),
    "confirm_delivery": (ConfirmDeliveryInput, ToolResult[OpenToolData]),
    "record_cod": (RecordCodInput, ToolResult[OpenToolData]),
    "report_delivery_exception": (ReportDeliveryExceptionInput, ToolResult[OpenToolData]),
    "reschedule_delivery": (RescheduleDeliveryInput, ToolResult[OpenToolData]),
    "list_pending_approvals": (ToolInput, ToolResult[PendingApprovalsData]),
    "get_order": (OrderInput, ToolResult[GetOrderData]),
    "approve": (ApprovalInput, ToolResult[OpenToolData]),
    "reject": (RejectInput, ToolResult[OpenToolData]),
    "credit_exposure": (CustomerInput, ToolResult[CreditExposureData]),
}
