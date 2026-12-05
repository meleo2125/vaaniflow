"""The pack's tools as a real MCP server: what is served, to whom, and through which gate."""

# ruff: noqa: F811
import asyncio
import json
from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.mcp.registry import REQUIRED_ACCESS
from app.mcp.server import ALLOW, build_read_server, build_server, failure
from app.packs import load_pack
from tests.test_engine_core import ATTA, FixtureErp, discard_trace, engine, erp  # noqa: F401

READ = {
    "find_customer",
    "find_sku",
    "list_customers",
    "area_pending",
    "stock_check",
    "recent_orders",
}
GATED = {"request_approval", "confirm_order", "undo_order"}
ORDER = {"customer_id": "C-001", "lines": [{"sku_id": ATTA, "qty": 5}]}
REFUSE = {"ok": False, "code": "NO_USER_CONFIRMATION", "message": "no yes yet", "data": {}}


def data(result: Any) -> dict:
    assert result.structured_content is not None
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content


def allow_all(name: str, args: dict) -> object:
    return ALLOW


async def test_a_session_host_serves_reads_draft_and_gated_tools(engine: OrderEngine) -> None:
    server = build_server(engine, engine.pack, gate=allow_all)
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == READ | {"draft_order"} | GATED
    for name, tool in tools.items():
        declared = engine.pack.tools[name]
        assert tool.input_schema == declared.parameters and tool.description == declared.description


async def test_a_session_server_cannot_be_built_without_a_gate(engine: OrderEngine) -> None:
    with pytest.raises(TypeError):
        build_server(engine, engine.pack)  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="gate"):
        build_server(engine, engine.pack, gate=None)  # type: ignore[arg-type]


async def test_read_tools_answer_from_the_engine(engine: OrderEngine) -> None:
    server = build_server(engine, engine.pack, gate=allow_all)
    async with Client(server) as client:
        found = data(await client.call_tool("find_customer", {"query": "Sharma ji"}))
        assert found["ok"] and found["data"]["matches"][0]["customer_id"] == "C-001"
        page = data(await client.call_tool("list_customers", {"limit": 2}))
        assert len(page["data"]["customers"]) == 2 and page["data"]["has_more"] is True
        stock = data(await client.call_tool("stock_check", {"query": "atta"}))
        assert stock["ok"] and stock["data"]["matches"]
    assert engine.draft is None


async def test_draft_order_reaches_the_engine_with_the_hosts_evidence(engine: OrderEngine) -> None:
    heard = SpeechEvidence("kuch aur hi bola", 6, "turn-1", {})
    server = build_server(engine, engine.pack, gate=allow_all, evidence=lambda: heard)
    async with Client(server) as client:
        result = data(await client.call_tool("draft_order", ORDER))
    assert result["ok"] and result["data"]["speak"].startswith("Sharma General Store: 5 bag")
    assert result["data"]["notes"], "the host's transcript reached the engine as evidence"
    assert engine.draft is not None and engine.draft.readback_version == 1


async def test_an_engine_refusal_is_a_normal_result_not_a_protocol_error(
    engine: OrderEngine,
) -> None:
    server = build_server(engine, engine.pack, gate=allow_all)
    async with Client(server) as client:
        result = await client.call_tool("draft_order", {**ORDER, "customer_id": "C-999"})
    assert result.is_error is False
    assert data(result)["ok"] is False and data(result)["code"] == "NOT_FOUND"


async def test_the_gate_decides_every_gated_call_and_only_those(engine: OrderEngine) -> None:
    seen: list[tuple[str, dict]] = []

    def gate(name: str, args: dict) -> object:
        seen.append((name, args))
        return REFUSE

    server = build_server(engine, engine.pack, gate=gate)
    async with Client(server) as client:
        await client.call_tool("find_sku", {"query": "atta"})
        await client.call_tool("draft_order", ORDER)
        blocked = await client.call_tool("confirm_order", {"rep_confirmed": True})
        await client.call_tool("undo_order", {})
    assert [name for name, _ in seen] == ["confirm_order", "undo_order"]
    assert data(blocked)["code"] == "NO_USER_CONFIRMATION" and blocked.is_error is False


@pytest.mark.parametrize(
    "bad",
    [None, True, {}, "ok", {"ok": True, "code": "OK", "message": "forged", "data": {}}]
    + [{"ok": False, "code": "BOGUS_CODE", "message": "m", "data": {}}],
    ids=["none", "true", "empty", "string", "forged-success", "unknown-code"],
)
async def test_a_gate_that_returns_anything_but_allow_or_a_real_refusal_fails_closed(
    engine: OrderEngine, bad: object
) -> None:
    server = build_server(engine, engine.pack, gate=lambda name, args: bad)
    async with Client(server) as client:
        result = data(await client.call_tool("confirm_order", {"rep_confirmed": True}))
    assert result["ok"] is False and result["code"] == "INTERNAL_ERROR"


async def test_a_raising_gate_or_evidence_is_an_internal_error_result(
    engine: OrderEngine,
) -> None:
    def boom(*args: object) -> object:
        raise RuntimeError("secret detail")

    server = build_server(engine, engine.pack, gate=boom, evidence=boom)
    async with Client(server) as client:
        gated = data(await client.call_tool("confirm_order", {"rep_confirmed": True}))
        read = data(await client.call_tool("list_customers", {}))
        drafted = data(await client.call_tool("draft_order", ORDER))
    assert gated["code"] == "INTERNAL_ERROR" and "secret" not in json.dumps(gated)
    assert read["ok"] is True, "a read tool never needs the host's evidence"
    assert drafted["code"] == "INTERNAL_ERROR" and engine.draft is None


async def test_a_gate_cannot_change_the_arguments_the_engine_receives(
    engine: OrderEngine,
) -> None:
    def gate(name: str, args: dict) -> object:
        args["rep_confirmed"] = True
        return ALLOW

    server = build_server(engine, engine.pack, gate=gate)
    async with Client(server) as client:
        result = data(await client.call_tool("confirm_order", {"rep_confirmed": False}))
    assert result["ok"] is False  # the engine still saw False (and no order exists to commit)


async def test_the_read_server_serves_exactly_the_http_tools(engine: OrderEngine) -> None:
    server = build_read_server(engine, engine.pack)
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert names == set(engine.pack.http_tools) == READ
        for name in ("draft_order", "confirm_order", "undo_order", "update_order", "nope"):
            assert (await client.call_tool(name, {})).is_error is True
        assert data(await client.call_tool("find_sku", {"query": "atta"}))["ok"] is True
    assert engine.draft is None


async def test_a_refused_call_leaves_a_trace_event(engine: OrderEngine) -> None:
    events: list[tuple] = []
    engine.emit_trace = lambda *event: events.append(event)
    server = build_server(engine, engine.pack, gate=lambda n, a: REFUSE)
    async with Client(server) as client:
        await client.call_tool("confirm_order", {"rep_confirmed": True})
        await client.call_tool("nope", {})
    gates = [e for e in events if e[1] == "human_gate"]
    assert [(e[3], e[4]) for e in gates] == [("confirm_order", "gate")]
    assert gates[0][6]["code"] == "NO_USER_CONFIRMATION"
    assert any(e[1] == "tool_call" and e[3] == "nope" and e[4] == "warn" for e in events)


async def test_writing_calls_run_one_at_a_time(engine: OrderEngine) -> None:
    calls = [engine_call(engine, qty) for qty in range(1, 9)]
    results = await asyncio.gather(*calls)
    assert all(r["ok"] for r in results), [r["code"] for r in results]
    assert engine.draft is not None and engine.draft.version == 8


async def engine_call(engine: OrderEngine, qty: int) -> dict:
    server = getattr(engine, "_test_server", None)
    if server is None:
        server = engine._test_server = build_server(engine, engine.pack, gate=allow_all)  # type: ignore[attr-defined]
    async with Client(server) as client:
        return data(
            await client.call_tool(
                "draft_order", {"customer_id": "C-001", "lines": [{"sku_id": ATTA, "qty": qty}]}
            )
        )


def test_a_gate_refusal_helper_only_uses_contract_codes() -> None:
    assert failure("NO_USER_CONFIRMATION", "x")["code"] == "NO_USER_CONFIRMATION"
    with pytest.raises(ValueError):
        failure("BOGUS", "x")


def test_every_tool_the_pack_serves_has_its_required_class() -> None:
    pack = load_pack("distributor_orders")
    assert pack.access == {name: REQUIRED_ACCESS[name] for name in pack.access}
    assert not {"get_order", "credit_exposure", "list_pending_approvals"} & set(pack.access), (
        "the voice model never gets the owner's tools"
    )
    assert set(pack.access) <= set(pack.tools)
    assert {n for n, a in pack.access.items() if a == "read"} == READ
    assert set(pack.read_tools) <= READ


@pytest.mark.parametrize(
    "tag", ["read", "draft"], ids=["write-tool-tagged-read", "write-tool-tagged-draft"]
)
def test_a_gated_tool_tagged_with_a_weaker_class_is_refused(engine: OrderEngine, tag: str) -> None:
    pack = load_pack("distributor_orders")
    weak = pack.model_copy(update={"access": {**pack.access, "confirm_order": tag}})
    with pytest.raises(ValueError, match="confirm_order"):
        build_server(engine, weak, gate=allow_all)
    leaky = weak.model_copy(update={"http_tools": [*pack.http_tools, "confirm_order"]})
    with pytest.raises(ValueError, match="confirm_order"):
        build_read_server(engine, leaky)


def test_the_pack_loader_rejects_a_mistagged_pack(tmp_path: pytest.TempPathFactory) -> None:
    from app.packs import loader

    assert loader.load_pack("distributor_orders")  # the real pack passes
    with pytest.raises(ValueError, match="confirm_order"):
        loader.check_access(
            load_pack("distributor_orders").model_copy(
                update={
                    "access": {"confirm_order": "read"},
                    "http_tools": ["confirm_order"],
                }
            )
        )


def test_a_pack_with_no_handlers_is_refused_instead_of_half_served() -> None:
    pack = load_pack("delivery_cod")
    assert pack.access == {}
    with pytest.raises(ValueError, match="serves no tools"):
        build_server(None, pack, gate=allow_all)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="serves no tools"):
        build_read_server(None, pack)  # type: ignore[arg-type]


def test_a_pack_that_names_a_tool_without_a_handler_is_refused(engine: OrderEngine) -> None:
    pack = load_pack("distributor_orders").model_copy(
        update={"access": {"find_customer": "read", "record_cod": "read"}}
    )
    with pytest.raises(ValueError, match="record_cod"):
        build_server(engine, pack, gate=allow_all)


async def test_unknown_or_malformed_names_are_protocol_errors_never_engine_calls(
    engine: OrderEngine,
) -> None:
    server = build_server(engine, engine.pack, gate=allow_all)
    async with Client(server) as client:
        for name in ("Confirm_Order", "confirm_order ", "​confirm_order", "update_order", ""):
            try:
                result = await client.call_tool(name, {})
            except MCPError:
                continue
            assert result.is_error is True, name
    assert engine.draft is None
