"""Serve one pack's tools to one session over MCP.

The tool list and schemas come from the frozen contract. Every call goes through
`app.agent.tools.dispatch`, so the engine stays the only code that writes.

Two builders, both explicit about who may call what:
- `build_server` is for the host that owns the rep's session (the gateway). It serves reads, the
  draft tool and the gated writes, and it must supply a gate and the trusted evidence. The gate
  returns `ALLOW` or a refusal. Anything else, or an exception, refuses (fail closed).
- `build_read_server` is for a client with no rep present. It serves `pack.http_tools`, which are
  read tools only, and takes no gate and no evidence. Give it its own engine, never a rep session's.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Final

import mcp_types as types
from google.genai import types as genai_types
from mcp.server import Server

from app.agent.tools import dispatch
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.mcp.registry import REQUIRED_ACCESS, Access
from app.packs import ActionPack
from app.tool_models import OpenToolData, ToolFailure

logger = logging.getLogger(__name__)
NO_SPEECH = SpeechEvidence()
CONTRACT = Path(__file__).resolve().parents[4] / "contracts" / "tools.json"


class _Allow:
    def __repr__(self) -> str:
        return "ALLOW"


ALLOW: Final = _Allow()
type Gate = Callable[[str, dict[str, object]], object]


@cache
def _result_codes() -> frozenset[str]:
    return frozenset(json.loads(CONTRACT.read_text(encoding="utf-8"))["result_codes"])


def failure(code: str, message: str) -> dict[str, object]:
    """A refusal shaped like every other engine result, with a contract result code."""
    if code not in _result_codes():
        raise ValueError(f"{code} is not a contract result code")
    return ToolFailure(ok=False, code=code, message=message, data=OpenToolData()).model_dump(
        mode="json"
    )


def _refusal(value: object) -> dict[str, object]:
    """A gate's answer that is not ALLOW, made safe: only a real failure result gets through."""
    if (
        isinstance(value, dict)
        and value.get("ok") is False
        and value.get("code") in _result_codes()
        and isinstance(value.get("message"), str)
    ):
        return value
    return failure("INTERNAL_ERROR", "The request could not be checked.")


def _refused(message: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(text=message)], is_error=True)


def _check_pack(pack: ActionPack) -> None:
    if not pack.access:
        raise ValueError(f"Pack {pack.id} serves no tools over MCP")
    for name, access in pack.access.items():
        if name not in REQUIRED_ACCESS:
            raise ValueError(f"No handler for tool {name} in pack {pack.id}")
        if access != REQUIRED_ACCESS[name]:
            raise ValueError(f"{name} must be {REQUIRED_ACCESS[name]}, not {access}, in {pack.id}")


def build_server(
    engine: OrderEngine,
    pack: ActionPack,
    *,
    gate: Gate,
    evidence: Callable[[], SpeechEvidence] = lambda: NO_SPEECH,
) -> Server:
    """The session host's server. `evidence()` is the rep's trusted turn; tools cannot supply it."""
    if not callable(gate):
        raise ValueError("A session server needs a gate")
    _check_pack(pack)
    return _build(engine, pack, dict(pack.access), evidence, gate)


def build_read_server(engine: OrderEngine, pack: ActionPack) -> Server:
    """Read tools only, for a client with no rep present. No gated or draft tool exists here."""
    _check_pack(pack)
    served = {
        name: pack.access[name] for name in pack.http_tools if pack.access.get(name) == "read"
    }
    if not served:
        raise ValueError(f"Pack {pack.id} serves no tools over MCP")
    return _build(engine, pack, served, lambda: NO_SPEECH, None)


def _build(
    engine: OrderEngine,
    pack: ActionPack,
    served: dict[str, Access],
    evidence: Callable[[], SpeechEvidence],
    gate: Gate | None,
) -> Server:
    # Reads change nothing and run side by side. Anything else runs one at a time, in arrival
    # order, because the engine's draft is one piece of state.
    writing = asyncio.Lock()

    async def list_tools(ctx: object, params: object) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    description=pack.tools[name].description,
                    input_schema=pack.tools[name].parameters,
                )
                for name in served
            ]
        )

    def run(name: str, args: dict[str, object], access: Access) -> dict[str, object]:
        try:
            if access == "gated" and gate is not None:
                answer = gate(name, dict(args))
                if answer is not ALLOW:
                    refusal = _refusal(answer)
                    engine.emit_trace(
                        engine.session_id,
                        "human_gate",
                        "rule",
                        name,
                        "gate",
                        0,
                        {"code": refusal["code"]},
                    )
                    return refusal
            heard = NO_SPEECH if access == "read" else evidence()
            call = genai_types.FunctionCall(name=name, args=dict(args))
            return dispatch(engine, call, heard)
        except Exception:
            logger.exception("MCP tool %s failed", name)
            return failure("INTERNAL_ERROR", "The request could not be completed.")

    async def call_tool(ctx: object, params: types.CallToolRequestParams) -> types.CallToolResult:
        name, args = params.name, dict(params.arguments or {})
        access = served.get(name)
        if access is None:
            engine.emit_trace(
                engine.session_id, "tool_call", "agent", name[:60], "warn", 0, {"served": False}
            )
            return _refused(f"Tool {name[:60]!r} is not available.")
        if access == "read":
            result = await asyncio.to_thread(run, name, args, access)
        else:
            async with writing:
                result = await asyncio.to_thread(run, name, args, access)
        return types.CallToolResult(
            content=[types.TextContent(text=json.dumps(result))], structured_content=result
        )

    return Server(f"vaaniflow-{pack.id}", on_list_tools=list_tools, on_call_tool=call_tool)
