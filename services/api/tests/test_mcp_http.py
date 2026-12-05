"""The read-only MCP endpoint: bearer token, read tools only, nothing else reachable."""

# ruff: noqa: F811
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.routing import Route

from app.engine.drafts import OrderEngine
from app.mcp.http import McpHttp
from tests.test_engine_core import FixtureErp, discard_trace, engine, erp  # noqa: F401

TOKEN = "t-ops-agent"
READ = {
    "find_customer",
    "find_sku",
    "list_customers",
    "area_pending",
    "stock_check",
    "recent_orders",
}
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Authorization": f"Bearer {TOKEN}",
}
INIT = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "ops-agent", "version": "1"},
    },
}


def rpc(method: str, params: dict | None = None, id: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}


@pytest.fixture
def http(engine: OrderEngine, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_TOKEN", TOKEN)
    mcp = McpHttp(lambda traces: engine)
    app = FastAPI(lifespan=mcp.lifespan)
    app.router.routes.append(Route("/mcp", mcp))
    with TestClient(app) as client:
        yield client


def call(client: TestClient, body: dict, headers: dict | None = None):
    return client.post("/mcp", json=body, headers=HEADERS if headers is None else headers)


def result(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def test_no_token_is_401_and_a_wrong_token_is_401(http: TestClient) -> None:
    bare = {k: v for k, v in HEADERS.items() if k != "Authorization"}
    assert call(http, INIT, bare).status_code == 401
    assert call(http, INIT, {**HEADERS, "Authorization": "Bearer nope"}).status_code == 401
    assert call(http, INIT, {**HEADERS, "Authorization": f"Basic {TOKEN}"}).status_code == 401
    assert (
        call(http, INIT, {**HEADERS, "X-Demo-Token": TOKEN, "Authorization": ""}).status_code == 401
    )
    assert call(http, INIT).status_code == 200


def test_the_rep_and_owner_tokens_do_not_open_it(
    http: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_TOKEN", "rep-secret")
    monkeypatch.setenv("OWNER_TOKEN", "owner-secret")
    for other in ("rep-secret", "owner-secret"):
        assert call(http, INIT, {**HEADERS, "Authorization": f"Bearer {other}"}).status_code == 401


def test_it_serves_exactly_the_read_tools(http: TestClient) -> None:
    call(http, INIT)
    listed = result(call(http, rpc("tools/list")))["result"]["tools"]
    assert {tool["name"] for tool in listed} == READ


@pytest.mark.parametrize(
    "name", ["draft_order", "request_approval", "confirm_order", "undo_order", "update_order", "x"]
)
def test_every_other_tool_is_unreachable(http: TestClient, engine: OrderEngine, name: str) -> None:
    call(http, INIT)
    body = result(
        call(http, rpc("tools/call", {"name": name, "arguments": {"rep_confirmed": True}}))
    )
    failed = "error" in body or body["result"].get("isError") is True
    assert failed, body
    assert engine.draft is None


def test_a_read_tool_answers_from_the_engine(http: TestClient) -> None:
    call(http, INIT)
    body = result(
        call(
            http, rpc("tools/call", {"name": "find_customer", "arguments": {"query": "Sharma ji"}})
        )
    )["result"]
    data = body["structuredContent"]
    assert data["ok"] and data["data"]["matches"][0]["customer_id"] == "C-001"
    assert json.loads(body["content"][0]["text"]) == data


def test_it_is_closed_when_no_token_is_configured(
    engine: OrderEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    built: list[int] = []
    mcp = McpHttp(lambda traces: built.append(1) or engine)
    app = FastAPI(lifespan=mcp.lifespan)
    app.router.routes.append(Route("/mcp", mcp))
    with TestClient(app) as client:
        assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 404
    assert built == [], "no engine is built when the endpoint is off"


def test_the_engine_behind_it_cannot_write(http: TestClient, engine: OrderEngine) -> None:
    assert engine.firestore is None


def test_the_default_engine_has_no_firestore_client_and_no_rep(monkeypatch) -> None:
    from app.mcp.http import default_engine

    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "localhost:8081")
    built = default_engine()
    assert built.firestore is None and built.rep_id is None
    assert built.session_id == "mcp-http"


def test_the_real_app_has_the_route_and_it_is_off_without_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    monkeypatch.delenv("MCP_TOKEN", raising=False)
    with TestClient(app) as client:
        assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 404
        assert client.get("/health").json() == {"status": "ok"}


def test_only_post_is_allowed_after_the_token_check(http: TestClient) -> None:
    for method in ("GET", "DELETE", "PUT"):
        reply = http.request(method, "/mcp", headers=HEADERS)
        assert reply.status_code == 405 and reply.headers["allow"] == "POST"
    bare = {k: v for k, v in HEADERS.items() if k != "Authorization"}
    assert http.get("/mcp", headers=bare).status_code == 401


def test_a_failed_engine_build_keeps_the_endpoint_closed_but_the_app_boots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)

    def broken(traces):
        raise RuntimeError("no credentials")

    mcp = McpHttp(broken)
    app = FastAPI(lifespan=mcp.lifespan)
    app.router.routes.append(Route("/mcp", mcp))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 404


def test_the_trace_writer_is_closed_when_the_app_stops(
    engine: OrderEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)
    seen: list = []
    mcp = McpHttp(lambda traces: seen.append(traces) or engine)
    app = FastAPI(lifespan=mcp.lifespan)
    with TestClient(app):
        assert not seen[0]._closed
    assert seen[0]._closed
