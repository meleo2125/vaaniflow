"""S6: the owner's read tools, the Ops pack, and the route that serves only them."""

# ruff: noqa: F811
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Route

from app.agent.tools import READ_ONLY_TOOLS
from app.engine.drafts import OrderEngine
from app.mcp.http import McpHttp
from app.packs import load_pack
from tests.test_engine_core import NOW, FixtureErp, discard_trace, engine, erp  # noqa: F401
from tests.test_mcp_http import HEADERS, INIT, rpc

OPS = {"get_order", "credit_exposure", "list_pending_approvals"}
CATALOG = {
    "find_customer",
    "find_sku",
    "list_customers",
    "area_pending",
    "stock_check",
    "recent_orders",
}


def pending(erp: FixtureErp, approval_id: str, order_id: str, status: str = "pending") -> None:
    erp.documents.setdefault("approvals", {})[approval_id] = {
        "order_id": order_id,
        "customer_id": erp.documents["orders"][order_id]["customer_id"],
        "reason_code": "CREDIT_LIMIT_EXCEEDED",
        "status": status,
        "created_at": NOW - timedelta(minutes=5),
    }


def test_credit_exposure_matches_the_customer_record(engine: OrderEngine, erp: FixtureErp) -> None:
    row = erp.get_customer("C-001")
    result = engine.credit_exposure({"customer_id": "C-001"})
    assert result.ok
    data = result.data
    assert (data.credit_limit, data.outstanding) == (row["credit_limit"], row["outstanding"])
    assert data.available == row["credit_limit"] - row["outstanding"]
    assert data.overdue == row.get("overdue", 0) and data.name == row["name"]


@pytest.mark.parametrize("args", [{}, {"customer_id": 5}, {"customer_id": "C-001", "x": 1}])
def test_credit_exposure_rejects_bad_arguments(engine: OrderEngine, args: dict) -> None:
    assert engine.credit_exposure(args).code == "INVALID_STATE"


def test_credit_exposure_of_an_unknown_customer_is_not_found(engine: OrderEngine) -> None:
    assert engine.credit_exposure({"customer_id": "C-999"}).code == "NOT_FOUND"


def test_get_order_returns_the_stored_order(engine: OrderEngine, erp: FixtureErp) -> None:
    stored = erp.documents["orders"]["A-1000"]
    result = engine.get_order({"order_id": "A-1000"})
    assert result.ok
    data = result.data
    assert data.total == stored["total"] and data.status == stored["status"]
    assert [(line.sku_id, line.qty, line.line_total) for line in data.lines] == [
        (line["sku_id"], line["qty"], line["line_total"]) for line in stored["lines"]
    ]
    assert data.customer_name == erp.get_customer(stored["customer_id"])["name"]


def test_get_order_of_an_unknown_or_malformed_id(engine: OrderEngine) -> None:
    assert engine.get_order({"order_id": "A-9999"}).code == "NOT_FOUND"
    assert engine.get_order({"order_id": 7}).code == "INVALID_STATE"
    assert engine.get_order({}).code == "INVALID_STATE"


def test_pending_approvals_lists_only_pending_ones_with_the_order_total(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    pending(erp, "AP-0001", "A-1000")
    pending(erp, "AP-0002", "A-1001", status="approved")
    result = engine.list_pending_approvals({})
    assert result.ok and result.data.total == 1
    row = result.data.approvals[0]
    assert (row.approval_id, row.order_id) == ("AP-0001", "A-1000")
    assert row.order_total == erp.documents["orders"]["A-1000"]["total"]
    assert row.customer_name == erp.get_customer(row.customer_id)["name"]
    assert row.reason_code == "CREDIT_LIMIT_EXCEEDED"


def test_pending_approvals_takes_no_arguments_and_is_empty_when_none(
    engine: OrderEngine,
) -> None:
    assert engine.list_pending_approvals({}).data.approvals == []
    assert engine.list_pending_approvals({"x": 1}).code == "INVALID_STATE"


def test_the_reads_change_nothing(engine: OrderEngine, erp: FixtureErp) -> None:
    import copy

    pending(erp, "AP-0001", "A-1000")
    before = copy.deepcopy(erp.documents)
    engine.credit_exposure({"customer_id": "C-001"})
    engine.get_order({"order_id": "A-1000"})
    engine.list_pending_approvals({})
    assert erp.documents == before and engine.draft is None


def test_the_ops_pack_serves_exactly_the_three_reads_and_no_write() -> None:
    pack = load_pack("ops_agent_text")
    assert set(pack.access) == set(pack.http_tools) == OPS
    assert set(pack.access.values()) == {"read"}
    assert {"approve", "reject"} <= set(pack.tools) and not {"approve", "reject"} & set(pack.access)
    assert OPS <= READ_ONLY_TOOLS


# ---- the route --------------------------------------------------------------------------------

OPS_TOKEN = "ops-token"


def ops_app(engine: OrderEngine, monkeypatch: pytest.MonkeyPatch, *, catalog_token: str = "cat"):
    monkeypatch.setenv("OPS_MCP_TOKEN", OPS_TOKEN)
    monkeypatch.setenv("MCP_TOKEN", catalog_token)
    ops = McpHttp(lambda traces: engine, tools_pack="ops_agent_text", token_env="OPS_MCP_TOKEN")
    cat = McpHttp(lambda traces: engine)
    app = FastAPI()
    app.router.routes.append(Route("/mcp", cat))
    app.router.routes.append(Route("/mcp/ops", ops))

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def both(api):
        async with cat.lifespan(api), ops.lifespan(api):
            yield

    app.router.lifespan_context = both
    return app


def test_each_route_serves_its_own_tools_under_its_own_token(
    engine: OrderEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat_headers = {**HEADERS, "Authorization": "Bearer cat"}
    ops_headers = {**HEADERS, "Authorization": f"Bearer {OPS_TOKEN}"}
    with TestClient(ops_app(engine, monkeypatch)) as client:

        def names(path: str, headers: dict) -> set[str]:
            client.post(path, json=INIT, headers=headers)
            reply = client.post(path, json=rpc("tools/list"), headers=headers)
            return {t["name"] for t in reply.json()["result"]["tools"]}

        assert names("/mcp", cat_headers) == CATALOG
        assert names("/mcp/ops", ops_headers) == OPS
        # Neither token opens the other route.
        assert client.post("/mcp/ops", json=INIT, headers=cat_headers).status_code == 401
        assert client.post("/mcp", json=INIT, headers=ops_headers).status_code == 401


def test_the_ops_route_cannot_approve_reject_or_order(
    engine: OrderEngine, erp: FixtureErp, monkeypatch: pytest.MonkeyPatch
) -> None:
    import copy

    pending(erp, "AP-0001", "A-1000")
    before = copy.deepcopy(erp.documents)
    headers = {**HEADERS, "Authorization": f"Bearer {OPS_TOKEN}"}
    with TestClient(ops_app(engine, monkeypatch)) as client:
        client.post("/mcp/ops", json=INIT, headers=headers)
        for name, args in [
            ("approve", {"approval_id": "AP-0001"}),
            ("reject", {"approval_id": "AP-0001", "reason": "x"}),
            ("confirm_order", {"rep_confirmed": True}),
            ("draft_order", {"customer_id": "C-001", "lines": []}),
            ("undo_order", {}),
            ("find_customer", {"query": "Sharma"}),
        ]:
            body = client.post(
                "/mcp/ops",
                json=rpc("tools/call", {"name": name, "arguments": args}),
                headers=headers,
            ).json()
            assert "error" in body or body["result"]["isError"] is True, name
        read = client.post(
            "/mcp/ops",
            json=rpc("tools/call", {"name": "list_pending_approvals", "arguments": {}}),
            headers=headers,
        ).json()["result"]["structuredContent"]
        assert read["data"]["total"] == 1
    assert erp.documents == before


def test_the_ops_route_is_off_without_its_token(
    engine: OrderEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = ops_app(engine, monkeypatch)
    monkeypatch.delenv("OPS_MCP_TOKEN")
    with TestClient(app) as client:
        assert client.post("/mcp/ops", json=INIT, headers=HEADERS).status_code == 404


def test_get_order_with_an_incomplete_record_is_a_failure_not_an_exception(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    broken = dict(erp.documents["orders"]["A-1000"])
    del broken["created_at"]
    erp.documents["orders"]["A-2000"] = broken
    erp.documents["orders"]["A-2001"] = {**broken, "created_at": NOW, "status": "mystery"}
    for order_id in ("A-2000", "A-2001"):
        assert engine.get_order({"order_id": order_id}).code == "INVALID_STATE"


def test_a_malformed_approval_is_left_out_and_a_missing_order_has_no_total(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    pending(erp, "AP-0001", "A-1000")
    erp.documents["approvals"]["AP-0002"] = {"status": "pending"}  # no order, no created_at
    pending(erp, "AP-0003", "A-1001")
    del erp.documents["orders"]["A-1001"]
    result = engine.list_pending_approvals({})
    assert result.ok and result.data.total == 3
    rows = {row.approval_id: row for row in result.data.approvals}
    assert set(rows) == {"AP-0001", "AP-0003"}
    assert rows["AP-0003"].order_total is None
    assert "order_total" not in rows["AP-0003"].model_dump(mode="json")


def test_one_token_cannot_open_both_routes(
    engine: OrderEngine, monkeypatch: pytest.MonkeyPatch
) -> None:

    monkeypatch.setenv("MCP_TOKEN", "same")
    monkeypatch.setenv("OPS_MCP_TOKEN", "same")
    ops = McpHttp(
        lambda traces: engine,
        tools_pack="ops_agent_text",
        token_env="OPS_MCP_TOKEN",
        not_same_as="MCP_TOKEN",
    )
    app = FastAPI(lifespan=ops.lifespan)
    app.router.routes.append(Route("/mcp/ops", ops))
    headers = {**HEADERS, "Authorization": "Bearer same"}
    with TestClient(app) as client:
        assert client.post("/mcp/ops", json=INIT, headers=headers).status_code == 404
