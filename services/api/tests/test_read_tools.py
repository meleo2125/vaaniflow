"""D-78: read-only tools answer questions from the system of record and change nothing."""

import copy

from google.genai import types

from app.agent.tools import READ_ONLY_TOOLS, dispatch
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp, discard_trace


def make() -> tuple[OrderEngine, FixtureErp]:
    erp = FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="reads",
        draft_id="DR-READ",
        route=4,
        clock=lambda: NOW,
        emit_trace=discard_trace,
    )
    return engine, erp


def test_list_customers_names_every_retailer_without_money_figures() -> None:
    engine, erp = make()
    names = {row["name"] for row in erp.list_customers()}
    rows = []
    for offset in range(0, len(names), 5):
        result = engine.list_customers({"offset": offset})
        assert result.ok and result.code == "OK"
        rows += result.data.customers
    assert {c.name for c in rows} == names and len(rows) == len(names)
    result = engine.list_customers()
    sharma = next(c for c in result.data.customers if c.customer_id == "C-001")
    assert sharma.on_route_today is True and sharma.status == "active"
    assert not hasattr(sharma, "outstanding") and not hasattr(sharma, "credit_limit")


def test_list_customers_returns_one_short_page_with_the_total() -> None:
    engine, erp = make()
    total = len(erp.list_customers())
    first = engine.list_customers()
    assert first.ok and len(first.data.customers) == 5 < total
    assert first.data.total == total and first.data.has_more is True
    assert first.data.next and "offset" in first.data.next
    # Retailers on today's route come first, then by name.
    keys = [(not c.on_route_today, c.name) for c in first.data.customers]
    assert keys == sorted(keys)
    second = engine.list_customers({"limit": 5, "offset": 5})
    assert second.data.has_more is False and second.data.next is None
    assert not {c.customer_id for c in first.data.customers} & {
        c.customer_id for c in second.data.customers
    }


def test_list_customers_honours_a_smaller_limit_and_an_offset_past_the_end() -> None:
    engine, _ = make()
    assert len(engine.list_customers({"limit": 2}).data.customers) == 2
    past = engine.list_customers({"offset": 500})
    assert past.ok and past.data.customers == [] and past.data.has_more is False


def test_list_customers_refuses_an_unbounded_or_malformed_request() -> None:
    engine, _ = make()
    for bad in ({"limit": 11}, {"limit": 0}, {"offset": -1}, {"limit": "all"}, {"sneaky": 1}):
        result = engine.list_customers(bad)
        assert not result.ok and result.code == "INVALID_STATE", bad


def test_stock_check_reports_available_units() -> None:
    engine, erp = make()
    result = engine.stock_check("atta")
    assert result.ok
    assert 1 <= len(result.data.matches) <= 3
    for match in result.data.matches:
        row = erp.get_sku(match.sku_id)
        assert match.available == row["stock"] - row["reserved"]
        assert match.unit == row["unit"] and match.name == row["name"]
        assert match.status == row.get("status", "active")


def test_stock_check_for_an_unknown_product_says_so() -> None:
    engine, _ = make()
    result = engine.stock_check("zzzz qqqq")
    assert not result.ok and result.code == "NOT_FOUND"


def test_recent_orders_lists_a_retailers_latest_orders_newest_first() -> None:
    engine, erp = make()
    result = engine.recent_orders("Sharma ji")
    assert result.ok
    assert result.data.customer_id == "C-001"
    assert result.data.orders, "the seed has orders for C-001"
    ids = [order.order_id for order in result.data.orders]
    assert all(erp.get_order(i)["customer_id"] == "C-001" for i in ids)
    assert len(ids) <= 5
    stamps = [order.placed_at for order in result.data.orders]
    assert stamps == sorted(stamps, reverse=True)


def test_recent_orders_for_two_retailers_asks_which() -> None:
    engine, _ = make()
    result = engine.recent_orders("Sharma")
    assert result.ok and result.code == "AMBIGUOUS"
    assert result.data.next is not None and result.data.orders == []


def test_reads_change_nothing() -> None:
    engine, erp = make()
    before = copy.deepcopy(erp.documents)
    engine.list_customers()
    engine.stock_check("atta")
    engine.recent_orders("Sharma ji")
    assert erp.documents == before
    assert engine.draft is None and engine.claims.status is None


def test_dispatch_routes_the_read_tools_and_rejects_stray_arguments() -> None:
    engine, _ = make()
    evidence = SpeechEvidence(transcript="kaun kaun se retailers hain", turn_id="t1", typed=True)

    def call(name: str, **args: object) -> dict:
        return dispatch(engine, types.FunctionCall(name=name, args=args), evidence)

    assert call("list_customers")["ok"] is True
    assert len(call("list_customers", limit=2)["data"]["customers"]) == 2
    assert call("list_customers", limit=500)["ok"] is False
    assert call("stock_check", query="atta")["ok"] is True
    assert call("recent_orders", query="Sharma ji")["ok"] is True
    assert call("list_customers", sneaky="x")["ok"] is False
    assert call("stock_check")["ok"] is False
    assert {"list_customers", "stock_check", "recent_orders"} <= READ_ONLY_TOOLS
