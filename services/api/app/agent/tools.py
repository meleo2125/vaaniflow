"""Dispatch the enabled Live tools through the order engine."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

from google.genai import types

from app.agent.evidence import typed_quantities
from app.agent.live import data_tools_on, order_tool
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.tool_models import OpenToolData, ToolFailure

logger = logging.getLogger(__name__)


def turn_evidence(
    engine: OrderEngine,
    text: str,
    turn_id: str,
    *,
    typed: bool = True,
    snr_db: float | None = None,
) -> SpeechEvidence:
    """The rep's own words for one turn. Slate mode leaves quantities to the engine."""
    quantities: dict[str, int] = {}
    if order_tool() == "legacy":
        lines = engine.draft.lines if engine.draft else []
        single_line = (lines[0].sku_id, lines[0].unit) if len(lines) == 1 else None
        quantities = typed_quantities(text, engine.pack, engine.erp.list_skus(), single_line)
    return SpeechEvidence(
        transcript=text, turn_id=turn_id, quantities=quantities, typed=typed, snr_db=snr_db
    )


# What the model is told when a tool raised: the outcome of a write is unknown, so it must not claim
# either result. The exception text stays in the service log (it can carry internal addresses).
_TOOL_ERROR_NEXT = (
    "Do not say the order is placed, booked, cancelled or failed. Tell the rep there was a system "
    "problem and ask them to say it again."
)


def dispatch(
    engine: OrderEngine,
    call: types.FunctionCall,
    evidence: SpeechEvidence,
) -> dict[str, object]:
    """Run one tool. A tool that raises is traced and answered as INTERNAL_ERROR (D-100)."""
    try:
        return _dispatch(engine, call, evidence)
    except Exception as error:
        logger.warning("Tool %s raised %s: %s", call.name, type(error).__name__, str(error)[:200])
        engine.emit_trace(
            engine.session_id,
            "error",
            "rule",
            str(call.name),
            "error",
            0,
            {"error": type(error).__name__},
        )
        return ToolFailure(
            ok=False,
            code="INTERNAL_ERROR",
            message="The tool could not finish.",
            data=OpenToolData(next=_TOOL_ERROR_NEXT),
        ).model_dump(mode="json")


def _dispatch(
    engine: OrderEngine,
    call: types.FunctionCall,
    evidence: SpeechEvidence,
) -> dict[str, object]:
    args = call.args or {}
    name = call.name
    if name in ("find_customer", "find_sku") and args.keys() == {"query"}:
        query = args["query"]
        if isinstance(query, str):
            lookup = engine.find_customer if name == "find_customer" else engine.find_sku
            return lookup(query).model_dump(mode="json")
    elif name == "list_customers":
        return engine.list_customers(dict(args)).model_dump(mode="json")
    elif name == "area_pending":
        return engine.area_pending(dict(args)).model_dump(mode="json")
    elif name in ("describe_data", "query_data") and data_tools_on():
        return getattr(engine, name)(dict(args)).model_dump(mode="json")
    elif name in ("stock_check", "recent_orders") and args.keys() == {"query"}:
        query = args["query"]
        if isinstance(query, str):
            read = engine.stock_check if name == "stock_check" else engine.recent_orders
            return read(query).model_dump(mode="json")
    elif name in ("get_order", "credit_exposure", "list_pending_approvals"):
        return getattr(engine, name)(dict(args)).model_dump(mode="json")
    elif name == "draft_order":
        return engine.draft_order(args, evidence=evidence).model_dump(mode="json")
    elif name == "update_order":
        return engine.update_order(args, evidence=evidence).model_dump(mode="json")
    elif name == "request_approval":
        return engine.request_approval(args, evidence=evidence).model_dump(mode="json")
    elif name == "upsert_draft":
        return engine.upsert_draft(args, evidence=evidence).model_dump(mode="json")
    elif name == "edit_draft_line":
        return engine.edit_draft_line(args, evidence=evidence).model_dump(mode="json")
    elif name == "validate_draft" and not args:
        return engine.validate_draft(evidence=evidence).model_dump(mode="json")
    elif name == "readback" and not args:
        return engine.readback().model_dump(mode="json")
    elif name == "confirm_order":
        return engine.confirm_order(args).model_dump(mode="json")
    elif name == "undo_order":
        # Only the rep's own words undo an order: a plain command, or a yes to the engine's offer.
        return engine.request_undo(evidence.transcript or engine.last_heard).model_dump(mode="json")
    return ToolFailure(
        ok=False,
        code="INVALID_STATE",
        message="This tool or its arguments are unavailable in this session.",
        data=OpenToolData(),
    ).model_dump(mode="json")


# Pure catalog reads: they change no engine state, so a batch of them may run at once.
READ_ONLY_TOOLS = frozenset(
    {
        "find_customer",
        "find_sku",
        "list_customers",
        "area_pending",
        "describe_data",
        "query_data",
        "stock_check",
        "recent_orders",
        "get_order",
        "credit_exposure",
        "list_pending_approvals",
    }
)


async def dispatch_batch(
    engine: OrderEngine,
    calls: Sequence[types.FunctionCall],
    evidence: SpeechEvidence,
    *,
    dispatcher: Callable[..., dict[str, object]] = dispatch,
    caller: Callable[[types.FunctionCall], Awaitable[dict[str, object]]] | None = None,
) -> list[dict[str, object]]:
    """Run one tool-call batch. Consecutive lookups run concurrently; everything else in order.

    `caller` runs a call somewhere else (the MCP server); without it `dispatcher` runs it here."""

    async def run(call: types.FunctionCall) -> dict[str, object]:
        if caller is not None:
            return await caller(call)
        return await asyncio.to_thread(dispatcher, engine, call, evidence)

    results: list[dict[str, object]] = []
    lookups: list[types.FunctionCall] = []

    async def flush() -> None:
        if lookups:
            results.extend(await asyncio.gather(*(run(call) for call in lookups)))
            lookups.clear()

    for call in calls:
        if call.name in READ_ONLY_TOOLS:
            lookups.append(call)
            continue
        await flush()
        results.append(await run(call))
    await flush()
    return results
