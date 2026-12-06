"""D-94: `describe_data` and `query_data`, general read tools over the ERP records.

The model decides which entity, filters, fields, order and aggregate it needs. The engine checks the
request against the declared fields, reads the ERP, answers, and never returns a hidden field
(credit, dues, phones). Nothing is written."""

import copy
from datetime import timedelta

import pytest
from google.genai import types

from app.agent import live
from app.agent.tools import READ_ONLY_TOOLS, dispatch
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.mcp.registry import REQUIRED_ACCESS
from app.packs import load_pack
from app.tool_models import TOOL_MODELS
from tests.test_area import SV_ROAD, make, place
from tests.test_engine_core import NOW

HIDDEN = ("outstanding", "credit_limit", "overdue", "whatsapp", "aliases", "language")


def q(engine: OrderEngine, **request: object):
    return engine.query_data(request)


def rows(result) -> list[dict]:
    assert result.ok, result
    return result.data.rows


def names(result) -> list[str]:
    return [row["name"] for row in rows(result)]


# ---- describe_data -----------------------------------------------------------------------------


def test_describe_lists_the_entities_and_their_fields() -> None:
    engine, _ = make()
    result = engine.describe_data({})
    assert result.ok and result.code == "OK"
    entities = {e["name"]: e for e in result.data.entities}
    assert set(entities) == {"retailers", "orders", "products"}
    retailer_fields = {f["name"] for f in entities["retailers"]["fields"]}
    assert {"name", "area", "address", "status", "handled_today", "last_order"} <= retailer_fields
    assert {"stock", "available", "price"} <= {f["name"] for f in entities["products"]["fields"]}
    assert {"total", "status", "placed_at"} <= {f["name"] for f in entities["orders"]["fields"]}


def test_describe_never_offers_a_hidden_field_and_says_what_is_restricted() -> None:
    engine, _ = make()
    result = engine.describe_data({})
    offered = {f["name"] for e in result.data.entities for f in e["fields"]}
    assert not offered & set(HIDDEN)
    assert "credit" in result.data.restricted.lower() and "phone" in result.data.restricted.lower()


def test_describe_one_entity_and_an_unknown_one() -> None:
    engine, _ = make()
    one = engine.describe_data({"entity": "products"})
    assert [e["name"] for e in one.data.entities] == ["products"]
    bad = engine.describe_data({"entity": "invoices"})
    assert not bad.ok and bad.code == "INVALID_STATE"
    assert "retailers" in bad.message


# ---- retailers ---------------------------------------------------------------------------------


def test_an_address_comes_from_a_name_lookup() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "name", "op": "like", "value": "Gupta Provision"}],
        select=["name", "address", "area"],
    )
    assert rows(result) == [
        {
            "name": "Gupta Provision",
            "address": "27 SV Road, opposite the post office",
            "area": "SV Road",
        }
    ]
    assert result.data.total == 1 and result.data.ambiguous is False


def test_a_name_with_its_area_in_the_same_breath_finds_one_retailer() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "name", "op": "like", "value": "SV Road wale Sharma ji"}],
        select=["customer_id"],
    )
    assert rows(result) == [{"customer_id": "C-001"}]


def test_a_surname_that_fits_two_retailers_is_flagged_not_guessed() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "name", "op": "like", "value": "Sharma"}],
        select=["name", "area"],
    )
    assert result.ok and result.data.ambiguous is True
    assert {"Sharma General Store", "Sharma Kirana"} <= set(names(result))
    assert "ask" in (result.data.note or "").lower()


def test_an_unknown_name_is_flagged_not_answered_as_if_it_were_found() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "name", "op": "like", "value": "Zzyzx Traders"}],
    )
    # "Traders" is a shop word, not a name: it must not bring in Patel Traders (D-98). An unknown
    # name finds nothing, so the agent says so instead of answering about another retailer.
    assert result.ok and result.data.rows == [] and result.data.total == 0


@pytest.mark.parametrize("spoken", ["SV Road", "sv road", "S V Road", "SV Road area", "एसवी रोड"])
def test_the_area_is_matched_the_way_it_is_spoken(spoken: str) -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "area", "op": "like", "value": spoken}],
        select=["customer_id"],
        limit=10,
    )
    assert {row["customer_id"] for row in rows(result)} == SV_ROAD


def test_an_unknown_area_says_which_areas_exist() -> None:
    engine, _ = make()
    result = q(engine, entity="retailers", where=[{"field": "area", "op": "like", "value": "Moon"}])
    assert result.ok and result.data.total == 0
    assert "SV Road" in (result.data.note or "")


def test_pending_in_an_area_is_just_a_filter() -> None:
    engine, erp = make()
    ask = {
        "entity": "retailers",
        "where": [
            {"field": "area", "op": "like", "value": "SV Road"},
            {"field": "handled_today", "op": "eq", "value": "false"},
        ],
        "select": ["customer_id"],
        "limit": 10,
    }
    assert {r["customer_id"] for r in rows(engine.query_data(ask))} == SV_ROAD
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(hours=1))
    after = engine.query_data(ask)
    assert {r["customer_id"] for r in rows(after)} == {"C-003", "C-004"} and after.data.total == 2


@pytest.mark.parametrize("status", ["rejected", "undone"])
def test_rejected_and_undone_orders_do_not_count_as_handled(status: str) -> None:
    engine, erp = make()
    place(erp, "A-2001", "C-001", status=status, age=timedelta(hours=1))
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "handled_today", "op": "eq", "value": "true"}],
    )
    assert result.data.total == 0


def test_today_starts_at_midnight_india_time_and_seed_history_is_not_a_visit() -> None:
    engine, erp = make()  # NOW is 17:30 on 28 Nov in India
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(hours=17))  # 00:30 today
    place(erp, "A-2002", "C-003", status="confirmed", age=timedelta(hours=18))  # 23:30 yesterday
    done = q(
        engine,
        entity="retailers",
        where=[{"field": "handled_today", "op": "eq", "value": "true"}],
        select=["customer_id"],
    )
    assert [r["customer_id"] for r in rows(done)] == ["C-001"]


def test_route_and_status_filters_and_paging() -> None:
    engine, _ = make()
    held = q(engine, entity="retailers", where=[{"field": "status", "op": "ne", "value": "active"}])
    assert held.data.total == 1 and names(held) == ["Khan Stores"]
    first = q(engine, entity="retailers", select=["customer_id"], limit=3)
    second = q(engine, entity="retailers", select=["customer_id"], limit=3, offset=3)
    assert first.data.total == 8 and first.data.has_more and len(rows(first)) == 3
    assert not {r["customer_id"] for r in rows(first)} & {r["customer_id"] for r in rows(second)}


def _only_orders_for(erp, customer_id: str) -> None:
    for order_id in [
        k for k, v in erp.documents["orders"].items() if v["customer_id"] == customer_id
    ]:
        del erp.documents["orders"][order_id]


def _last_order(engine: OrderEngine, customer_id: str) -> dict | None:
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "customer_id", "op": "eq", "value": customer_id}],
        select=["last_order"],
    )
    return rows(result)[0]["last_order"]


def test_the_last_order_comes_with_its_items() -> None:
    engine, erp = make()
    _only_orders_for(erp, "C-001")
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(days=2))
    erp.documents["orders"]["A-2001"]["lines"] = [
        {"sku_id": "SKU-ATTA-10", "qty": 8, "price": 420, "line_total": 3360}
    ]
    last = _last_order(engine, "C-001")
    assert last["order_id"] == "A-2001" and last["status"] == "confirmed"
    assert last["items"] == [{"name": "Atta 10 kg bag", "qty": 8, "unit": "bag"}]


def test_the_last_order_is_the_newest_whatever_its_status() -> None:
    engine, erp = make()
    _only_orders_for(erp, "C-001")
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(days=2))
    place(erp, "A-2002", "C-001", status="pending_approval", age=timedelta(hours=1))
    last = _last_order(engine, "C-001")
    assert last["order_id"] == "A-2002" and last["status"] == "pending_approval"
    assert last["items"] == []


def test_a_retailer_with_no_orders_has_no_last_order() -> None:
    engine, erp = make()
    for order_id in [k for k, v in erp.documents["orders"].items() if v["customer_id"] == "C-004"]:
        del erp.documents["orders"][order_id]
    result = q(
        engine,
        entity="retailers",
        where=[{"field": "customer_id", "op": "eq", "value": "C-004"}],
        select=["last_order", "order_count"],
    )
    assert rows(result) == [{"last_order": None, "order_count": 0}]


# ---- orders and products ------------------------------------------------------------------------


def test_counting_is_the_total_of_a_filter() -> None:
    engine, erp = make()
    confirmed = sum(1 for o in erp.documents["orders"].values() if o["status"] == "confirmed")
    result = q(
        engine,
        entity="orders",
        where=[{"field": "status", "op": "eq", "value": "confirmed"}],
        limit=1,
    )
    assert result.data.total == confirmed and len(rows(result)) == 1


def test_a_retailers_orders_by_name() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="orders",
        where=[{"field": "retailer", "op": "like", "value": "Gupta Provision"}],
        select=["order_id", "total"],
        order_by=[{"field": "placed_at", "dir": "desc"}],
        limit=10,
    )
    assert [r["order_id"] for r in rows(result)] == ["A-0901", "A-1003", "A-1004"]


def test_the_biggest_order_is_an_order_by_with_a_limit() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="orders",
        select=["order_id", "retailer", "total"],
        order_by=[{"field": "total", "dir": "desc"}],
        limit=1,
    )
    assert rows(result) == [{"order_id": "A-1003", "retailer": "Gupta Provision", "total": 24000}]


def test_an_aggregate_and_a_grouped_aggregate() -> None:
    engine, erp = make()
    biggest = max(int(o["total"]) for o in erp.documents["orders"].values())
    single = q(engine, entity="orders", aggregate=[{"fn": "max", "field": "total"}])
    assert single.data.groups == [{"max_total": biggest}]
    grouped = q(
        engine,
        entity="orders",
        group_by="retailer",
        aggregate=[{"fn": "sum", "field": "total", "name": "spent"}, {"fn": "count"}],
        order_by=[{"field": "spent", "dir": "desc"}],
        limit=2,
    )
    top = grouped.data.groups[0]
    assert top["retailer"] == "Patel Traders" and top["spent"] == 16800 + 16560 + 15360
    assert top["count"] == 3 and len(grouped.data.groups) == 2


def test_orders_since_today_use_the_india_day() -> None:
    engine, erp = make()
    place(erp, "A-2001", "C-001", status="confirmed", age=timedelta(hours=1))
    place(erp, "A-2002", "C-003", status="confirmed", age=timedelta(hours=20))
    result = q(
        engine,
        entity="orders",
        where=[{"field": "placed_at", "op": "gte", "value": "today"}],
        select=["order_id"],
    )
    ids = [r["order_id"] for r in rows(result)]
    assert "A-2001" in ids and "A-2002" not in ids


def test_the_lowest_stock_product_and_available_units() -> None:
    engine, erp = make()
    erp.documents["skus"]["SKU-ATTA-10"]["reserved"] = 25
    low = q(
        engine,
        entity="products",
        select=["name", "stock"],
        order_by=[{"field": "stock", "dir": "asc"}],
        limit=1,
    )
    assert rows(low)[0]["name"].lower().startswith("instant noodles")
    atta = q(
        engine,
        entity="products",
        where=[{"field": "name", "op": "like", "value": "10 kilo atta"}],
        select=["name", "available", "price"],
    )
    assert rows(atta)[0]["available"] == 175 and rows(atta)[0]["price"] > 0


# ---- safety --------------------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["outstanding", "credit_limit", "overdue", "whatsapp", "aliases"])
def test_a_hidden_field_is_refused_in_select_where_and_order(field: str) -> None:
    engine, _ = make()
    for request in (
        {"entity": "retailers", "select": [field]},
        {"entity": "retailers", "where": [{"field": field, "op": "gt", "value": "1"}]},
        {"entity": "retailers", "order_by": [{"field": field}]},
        {"entity": "orders", "group_by": field, "aggregate": [{"fn": "count"}]},
    ):
        result = engine.query_data(request)
        assert not result.ok and result.code == "INVALID_STATE"
        assert "not shared" in result.message


def test_no_hidden_value_ever_leaves_even_with_a_default_select() -> None:
    engine, _ = make()
    for entity in ("retailers", "orders", "products"):
        dumped = q(engine, entity=entity, limit=10).model_dump_json()
        for word in HIDDEN:
            assert word not in dumped


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"entity": "invoices"},
        {"entity": "retailers", "select": ["nope"]},
        {"entity": "retailers", "where": [{"field": "nope", "op": "eq", "value": "x"}]},
        {"entity": "retailers", "where": [{"field": "route", "op": "like", "value": "x"}]},
        {"entity": "retailers", "where": [{"field": "route", "op": "eq", "value": "abc"}]},
        {"entity": "retailers", "where": [{"field": "status", "op": "in"}]},
        {"entity": "retailers", "where": [{"field": "status", "op": "eq"}]},
        {"entity": "retailers", "where": [{"field": "status", "op": "regex", "value": "x"}]},
        {"entity": "retailers", "limit": 0},
        {"entity": "retailers", "limit": 11},
        {"entity": "retailers", "offset": -1},
        {"entity": "retailers", "colour": "red"},
        {"entity": "retailers", "where": [{"field": "name", "op": "eq", "value": "x"}] * 7},
        {"entity": "retailers", "select": ["name"] * 13},
        {"entity": "orders", "aggregate": [{"fn": "median", "field": "total"}]},
        {"entity": "orders", "aggregate": [{"fn": "sum"}]},
        {"entity": "orders", "aggregate": [{"fn": "sum", "field": "status"}]},
        {"entity": "orders", "group_by": "total", "aggregate": []},
        {"entity": "orders", "select": ["items"], "aggregate": [{"fn": "count"}]},
        {"entity": "retailers", "where": [{"field": "name", "op": "like", "value": None}]},
    ],
)
def test_a_bad_request_is_refused_with_a_reason_and_nothing_changes(bad: dict) -> None:
    engine, erp = make()
    before = copy.deepcopy(erp.documents)
    result = engine.query_data(bad)
    assert not result.ok and result.code == "INVALID_STATE" and result.message
    assert erp.documents == before and engine.draft is None


# ---- wiring ----


def test_dispatch_registry_and_pack_know_the_data_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATA_TOOLS", "on")
    engine, _ = make()
    evidence = SpeechEvidence(transcript="SV Road mein kaun baaki hai", turn_id="t1", typed=True)
    call = dispatch(
        engine,
        types.FunctionCall(
            name="query_data",
            args={
                "entity": "retailers",
                "where": [{"field": "area", "op": "like", "value": "SV Road"}],
                "select": ["name"],
            },
        ),
        evidence,
    )
    assert call["ok"] is True and call["data"]["total"] == 3
    described = dispatch(engine, types.FunctionCall(name="describe_data", args={}), evidence)
    assert described["ok"] is True
    stray = types.FunctionCall(name="query_data", args={"entity": "retailers", "x": 1})
    assert dispatch(engine, stray, evidence)["ok"] is False
    for name in ("query_data", "describe_data"):
        assert name in READ_ONLY_TOOLS and name in TOOL_MODELS
        assert REQUIRED_ACCESS[name] == "read"
    pack = load_pack("distributor_orders")
    assert {"query_data", "describe_data"} <= set(pack.tools)
    assert pack.data_tools == ["describe_data", "query_data"]


NARROW = {"list_customers", "area_pending", "stock_check", "recent_orders"}


@pytest.mark.parametrize("mode", [None, "legacy"])
def test_the_switch_is_off_by_default_and_swaps_the_read_tools_when_on(
    monkeypatch: pytest.MonkeyPatch, mode: str | None
) -> None:
    pack = load_pack("distributor_orders")
    if mode:
        monkeypatch.setenv("ORDER_TOOL", mode)
    monkeypatch.delenv("DATA_TOOLS", raising=False)
    off = live.model_tools(pack)
    assert NARROW <= off and not {"query_data", "describe_data"} & off
    monkeypatch.setenv("DATA_TOOLS", "on")
    on = live.model_tools(pack)
    assert {"query_data", "describe_data"} <= on and not NARROW & on
    assert {"confirm_order", "undo_order"} <= on
    monkeypatch.setenv("DATA_TOOLS", "off")
    assert live.model_tools(pack) == off


def test_fixture_clock_is_the_one_the_tests_expect() -> None:
    assert NOW.year == 2026


def test_the_prompt_teaches_the_data_tools_only_when_asked_to() -> None:
    from datetime import datetime

    from app.agent.prompt import build_prompt

    pack = load_pack("distributor_orders")
    when = datetime(2026, 12, 5, 10, 0)
    off = build_prompt(pack, when, "Sharma General Store")
    on = build_prompt(pack, when, "Sharma General Store", data=True)
    assert "area_pending" in off and "query_data" not in off
    assert "query_data" in on and "area_pending" not in on and "recent_orders" not in on
    assert "handled_today" in on and "ambiguous" in on and "SV Road" in on
    assert "{" in on and "ANSWERING QUESTIONS" in on and "SYSTEM EVENTS" in on


def test_a_grouped_question_with_no_matches_is_empty_not_refused() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="orders",
        where=[{"field": "total", "op": "gt", "value": "999999"}],
        group_by="retailer",
        aggregate=[{"fn": "count"}],
        order_by=[{"field": "count", "dir": "desc"}],
    )
    assert result.ok and result.data.groups == [] and result.data.total == 0


def test_a_product_said_loosely_does_not_bring_in_one_that_only_sounds_alike() -> None:
    engine, _ = make()
    result = q(
        engine,
        entity="products",
        where=[{"field": "name", "op": "like", "value": "atta"}],
        select=["name"],
    )
    assert sorted(names(result)) == ["Atta 10 kg bag", "Atta 20 kg bag", "Atta 5 kg bag"]


def test_ordering_a_grouped_answer_by_a_name_that_is_not_in_it_is_refused() -> None:
    engine, _ = make()
    result = engine.query_data(
        {
            "entity": "orders",
            "group_by": "retailer",
            "aggregate": [{"fn": "count"}],
            "order_by": [{"field": "total"}],
        }
    )
    assert not result.ok and "count" in (result.data.next or "")


@pytest.mark.parametrize("name", ["outstanding", "credit_limit", "overdue", "area"])
def test_a_result_cannot_be_named_after_a_hidden_figure_or_the_group(name: str) -> None:
    engine, _ = make()
    result = engine.query_data(
        {
            "entity": "retailers",
            "group_by": "area",
            "aggregate": [{"fn": "count", "name": name}],
        }
    )
    assert not result.ok and result.code == "INVALID_STATE"


def test_two_results_cannot_share_a_name() -> None:
    engine, _ = make()
    twice = [{"fn": "count", "name": "n"}, {"fn": "sum", "field": "total", "name": "n"}]
    assert not engine.query_data({"entity": "orders", "aggregate": twice}).ok


@pytest.mark.parametrize("field", ["credit_limit", "nope"])
def test_an_aggregate_field_is_refused_even_when_nothing_matches(field: str) -> None:
    engine, _ = make()
    result = engine.query_data(
        {
            "entity": "retailers",
            "where": [{"field": "name", "op": "eq", "value": "zzz"}],
            "group_by": "area",
            "aggregate": [{"fn": "sum", "field": field}],
        }
    )
    assert not result.ok


@pytest.mark.parametrize("value", ["9999-12-31", "0001-01-01", "9999-12-31T00:00:00"])
def test_a_date_far_outside_range_is_refused_not_a_crash(value: str) -> None:
    engine, _ = make()
    for op in ("eq", "lte", "gt"):
        result = engine.query_data(
            {"entity": "orders", "where": [{"field": "placed_at", "op": op, "value": value}]}
        )
        assert not result.ok and result.code == "INVALID_STATE"


def test_a_malformed_record_is_a_refusal_not_an_exception() -> None:
    engine, erp = make()
    del erp.documents["orders"]["A-1000"]["total"]
    result = engine.query_data({"entity": "orders"})
    assert not result.ok and result.code == "INVALID_STATE"


def test_an_average_is_whole_rupees() -> None:
    engine, _ = make()
    result = engine.query_data({"entity": "orders", "aggregate": [{"fn": "avg", "field": "total"}]})
    assert isinstance(result.data.groups[0]["avg_total"], int)


def test_a_hallucinated_data_call_is_unavailable_while_the_switch_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _ = make()
    evidence = SpeechEvidence(transcript="x", turn_id="t1", typed=True)
    monkeypatch.delenv("DATA_TOOLS", raising=False)
    call = types.FunctionCall(name="query_data", args={"entity": "retailers"})
    assert dispatch(engine, call, evidence)["ok"] is False
    monkeypatch.setenv("DATA_TOOLS", "on")
    assert dispatch(engine, call, evidence)["ok"] is True


def test_the_route_list_says_it_is_not_every_retailer_only_when_the_tools_are_on() -> None:
    from app.agent.prompt import catalog_block

    customers = [{"customer_id": "C-001", "name": "Sharma General Store", "aliases": []}]
    off = catalog_block(customers, [])
    on = catalog_block(customers, [], data=True)
    assert "NOT every retailer" not in off and "NOT every retailer" in on
    assert "query_data" in on and "C-001" in on
