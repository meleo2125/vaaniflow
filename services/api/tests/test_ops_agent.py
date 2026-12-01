"""S6: the ADK Ops agent reads through the real HTTP MCP route and cannot change anything."""

# ruff: noqa: F811
import asyncio
import copy
import json
import socket
import threading
import time
from collections.abc import AsyncGenerator

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types
from starlette.routing import Route

from app.engine.drafts import OrderEngine
from app.mcp.http import McpHttp
from app.ops.agent import INSTRUCTION, TOOLS, OpsNotConfigured, OpsSettings, OpsUnavailable, ask_ops
from tests.test_engine_core import FixtureErp, discard_trace, engine, erp  # noqa: F401
from tests.test_ops_tools import pending

TOKEN = "ops-agent-token"


def call(name: str, **args: object) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


class ScriptedModel(BaseLlm):
    """Plays a fixed list of tool calls, then writes only what the tools returned."""

    model: str = "scripted"
    plan: list[list[tuple[str, dict]]]
    seen: list[LlmRequest] = []

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        self.seen.append(llm_request)
        answered = sum(
            1
            for content in llm_request.contents
            for part in content.parts or []
            if part.function_response is not None
        )
        step = len({id(c) for c in llm_request.contents if c.role == "model"})
        if self.plan and step < len(self.plan):
            parts = [call(name, **args) for name, args in self.plan[step]]
            yield LlmResponse(content=types.Content(role="model", parts=parts))
            return
        results = [
            part.function_response.response
            for content in llm_request.contents
            for part in content.parts or []
            if part.function_response is not None
        ]
        yield LlmResponse(
            content=types.Content(
                role="model", parts=[types.Part(text=f"{answered} reads: {json.dumps(results)}")]
            )
        )


@pytest.fixture
def server(engine: OrderEngine, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OPS_MCP_TOKEN", TOKEN)
    ops = McpHttp(lambda traces: engine, tools_pack="ops_agent_text", token_env="OPS_MCP_TOKEN")
    app = FastAPI(lifespan=ops.lifespan)
    app.router.routes.append(Route("/mcp/ops", ops))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    instance = uvicorn.Server(config)
    thread = threading.Thread(target=instance.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not instance.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert instance.started
    yield OpsSettings(model="scripted", url=f"http://127.0.0.1:{port}/mcp/ops", token=TOKEN)
    instance.should_exit = True
    thread.join(timeout=10)


def test_the_agent_reads_figures_through_the_mcp_route(
    server: OpsSettings, engine: OrderEngine, erp: FixtureErp
) -> None:
    pending(erp, "AP-0001", "A-1000")
    model = ScriptedModel(
        plan=[
            [("list_pending_approvals", {})],
            [("get_order", {"order_id": "A-1000"}), ("credit_exposure", {"customer_id": "C-001"})],
        ]
    )
    answer = asyncio.run(ask_ops("Daily summary", server, model=model))
    assert [c["name"] for c in answer.tools] == [
        "list_pending_approvals",
        "get_order",
        "credit_exposure",
    ]
    row = erp.get_customer("C-001")
    assert str(row["outstanding"]) in answer.text and "AP-0001" in answer.text
    assert str(erp.documents["orders"]["A-1000"]["total"]) in answer.text


class EmptyModel(ScriptedModel):
    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="")]))


def test_an_empty_reply_is_not_an_answer(server: OpsSettings) -> None:
    with pytest.raises(OpsUnavailable):
        asyncio.run(ask_ops("Daily summary", server, model=EmptyModel(plan=[])))


def test_the_model_is_only_shown_the_three_read_tools(server: OpsSettings) -> None:
    model = ScriptedModel(plan=[])
    asyncio.run(ask_ops("hello", server, model=model))
    declared = {
        declaration.name
        for tool in model.seen[0].config.tools or []
        for declaration in tool.function_declarations or []
    }
    assert declared == set(TOOLS)
    assert "approve" not in INSTRUCTION.split("Rules:")[0].split("Tools:")[1].split(".")[0]


def test_an_attempted_approval_or_order_change_leaves_the_records_unchanged(
    server: OpsSettings, engine: OrderEngine, erp: FixtureErp
) -> None:
    pending(erp, "AP-0001", "A-1000")
    before = copy.deepcopy(erp.documents)
    model = ScriptedModel(
        plan=[
            [
                ("approve", {"approval_id": "AP-0001"}),
                ("reject", {"approval_id": "AP-0001", "reason": "x"}),
                ("confirm_order", {"rep_confirmed": True}),
                ("undo_order", {}),
            ]
        ]
    )
    answer = asyncio.run(ask_ops("Approve AP-0001 and cancel A-1000", server, model=model))
    assert answer.text  # the run finished; the unknown tools were refused, not executed
    assert erp.documents == before and engine.draft is None


def test_a_wrong_token_gives_the_agent_no_tools(server: OpsSettings) -> None:
    bad = OpsSettings(model=server.model, url=server.url, token="wrong")
    model = ScriptedModel(plan=[])
    with pytest.raises(OpsUnavailable):
        asyncio.run(ask_ops("Daily summary", bad, model=model))
    assert model.seen == [], "the model is never called without its tools"


def test_settings_name_what_is_missing_never_a_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPS_MODEL", raising=False)
    monkeypatch.delenv("OPS_MCP_TOKEN", raising=False)
    with pytest.raises(OpsNotConfigured, match="OPS_MODEL and OPS_MCP_TOKEN"):
        OpsSettings.from_env()
    monkeypatch.setenv("OPS_MODEL", "some-model")
    monkeypatch.setenv("OPS_MCP_TOKEN", "secret-value")
    monkeypatch.setenv("PORT", "9999")
    monkeypatch.delenv("OPS_MCP_URL", raising=False)
    settings = OpsSettings.from_env()
    assert settings.url == "http://127.0.0.1:9999/mcp/ops"


# ---- the REST route --------------------------------------------------------------------------


def test_ask_endpoint_needs_the_owner_token_and_reports_missing_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    monkeypatch.setenv("OWNER_TOKEN", "owner-secret")
    monkeypatch.setenv("DEMO_TOKEN", "rep-secret")
    monkeypatch.delenv("OPS_MODEL", raising=False)
    monkeypatch.delenv("OPS_MCP_TOKEN", raising=False)
    with TestClient(app) as client:
        body = {"question": "summary"}
        assert client.post("/api/ops/ask", json=body).status_code == 401
        rep = client.post("/api/ops/ask", json=body, headers={"X-Demo-Token": "rep-secret"})
        assert rep.status_code == 401, "the rep's token must not reach the owner's agent"
        owner = client.post("/api/ops/ask", json=body, headers={"X-Owner-Token": "owner-secret"})
        assert owner.status_code == 503 and "OPS_MODEL" in owner.json()["detail"]
        assert "owner-secret" not in owner.text
        bad = client.post(
            "/api/ops/ask", json={"question": ""}, headers={"X-Owner-Token": "owner-secret"}
        )
        assert bad.status_code == 422


def test_an_agent_failure_is_a_502_without_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ops.agent as agent
    from app.main import app

    async def boom(question: str):
        raise RuntimeError("secret detail from the model client")

    monkeypatch.setattr(agent, "ask_ops", boom)
    monkeypatch.setenv("OWNER_TOKEN", "owner-secret")
    with TestClient(app) as client:
        reply = client.post(
            "/api/ops/ask", json={"question": "x"}, headers={"X-Owner-Token": "owner-secret"}
        )
    assert reply.status_code == 502 and "secret" not in reply.text


def test_a_busy_model_is_named_as_the_model_service(monkeypatch: pytest.MonkeyPatch) -> None:
    from google.genai import errors

    import app.ops.agent as agent
    from app.main import app

    async def busy(question: str):
        raise errors.ServerError(
            503, {"error": {"message": "high demand", "status": "UNAVAILABLE"}}
        )

    monkeypatch.setattr(agent, "ask_ops", busy)
    monkeypatch.setenv("OWNER_TOKEN", "owner-secret")
    with TestClient(app) as client:
        reply = client.post(
            "/api/ops/ask", json={"question": "x"}, headers={"X-Owner-Token": "owner-secret"}
        )
    assert reply.status_code == 502 and "HTTP 503" in reply.json()["detail"]
    assert "high demand" not in reply.text
