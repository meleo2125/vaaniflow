"""ORDER_TOOL=mcp: the typed and voice gateways call the pack's tools through the MCP server."""

# ruff: noqa: F811
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai import types

from app.agent.live import live_config, model_tools
from app.agent.prompt import build_prompt, catalog_block
from app.connectors.firestore import FirestoreConnector
from app.packs import load_pack
from tests.test_text_gateway import ATTA, ScriptedLive, typed_session  # noqa: F401

FIRST = "Sharma ji ke yahan paanch bag das kilo atta likh do"


def order(qty: int) -> dict:
    return {"customer_id": "C-001", "lines": [{"sku_id": ATTA, "qty": qty}]}


SCRIPT: dict[str, list[list[tuple[str, dict]]]] = {
    "Sharma ji sau bag atta": [[("draft_order", order(100))]],
    "haan sau bag hi": [[("draft_order", order(100))]],
    FIRST: [[("draft_order", order(5))]],
    "nahi, chhe bag": [[("draft_order", order(6))]],
    "confirm kar do": [[("confirm_order", {"rep_confirmed": True})]],
    "kaun kaun se retailers hain": [[("list_customers", {"limit": 3})]],
    "dono order cancel kar do": [[("undo_order", {})]],
    "हां, कर दो": [[("undo_order", {})]],
    "purana tool": [[("update_order", {"customer": {"query": "Sharma ji"}})]],
    "Verma ji do bag": [
        [("draft_order", {"customer_id": "C-004", "lines": [{"sku_id": ATTA, "qty": 2}]})]
    ],
}


# Turns on which the scripted model says nothing, so the engine's own words show.
SILENT = {"Sharma ji sau bag atta"}


@pytest.fixture
def mcp_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORDER_TOOL", "mcp")


@pytest.fixture
def session(mcp_env, typed_session):
    ws, live, project, turn = typed_session
    original = live.send_client_content

    async def scripted(*, turns: types.Content, turn_complete: bool) -> None:
        await original(turns=turns, turn_complete=turn_complete)
        live.silent = turns.parts[0].text in SILENT
        live.split_stream = False
        if turns.parts[0].text in SCRIPT:
            live.calls = SCRIPT[turns.parts[0].text]

    live.send_client_content = scripted
    return ws, live, project, turn


def shown(events: list[dict]) -> str:
    return " ".join(event.get("text", "") for event in events)


def test_the_model_gets_exactly_the_packs_mcp_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    pack = load_pack("distributor_orders")
    monkeypatch.setenv("ORDER_TOOL", "mcp")
    assert model_tools(pack) == frozenset(pack.access)
    names = {d.name for d in live_config(pack, "p").tools[0].function_declarations}
    assert names == set(pack.access) and "update_order" not in names
    monkeypatch.delenv("ORDER_TOOL")
    assert "draft_order" not in {
        d.name for d in live_config(pack, "p").tools[0].function_declarations
    }


def test_the_mcp_prompt_teaches_whole_orders_and_lists_ids() -> None:
    from datetime import datetime

    pack = load_pack("distributor_orders")
    customers = [{"customer_id": "C-001", "name": "Sharma General Store", "aliases": ["Sharma ji"]}]
    skus = [{"sku_id": ATTA, "name": "Atta 10 kg bag", "unit": "bag", "aliases": ["atta"]}]
    prompt = build_prompt(
        pack,
        datetime(2026, 12, 1, 10),
        "Sharma General Store",
        catalog=catalog_block(customers, skus, mcp=True),
        mcp=True,
    )
    assert "C-001: Sharma General Store (Sharma ji)" in prompt
    assert "draft_order" in prompt and "WHOLE order" in prompt
    assert "update_order" not in prompt and "upsert_draft" not in prompt
    assert "send an id only together with heard" not in prompt


def test_typed_order_correct_confirm(session) -> None:
    ws, live, project, turn = session
    first = turn(FIRST)
    assert "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100. Confirm karun?" in shown(
        first
    )
    assert any(e["type"] == "draft.update" and e["draft"]["total"] == 2100 for e in first)
    assert FirestoreConnector(project).get_order("A-1042") is None
    second = turn("nahi, chhe bag")
    assert "6 bag Atta 10 kg bag, total Rs 2,520. Confirm karun?" in shown(second)
    committed = turn("haan")
    assert {"type": "order.update", "order_id": "A-1042", "status": "confirmed"} in committed
    erp = FirestoreConnector(project)
    assert erp.get_order("A-1042")["total"] == 2520 and erp.get_sku(ATTA)["stock"] == 194
    ws.send_json({"type": "stop"})


def test_typed_model_cannot_confirm_even_after_a_read_back(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("confirm kar do")
    assert live.responses["confirm_order"][-1]["code"] == "NO_USER_CONFIRMATION"
    assert FirestoreConnector(project).get_order("A-1042") is None
    ws.send_json({"type": "stop"})


def test_typed_questions_use_read_tools_and_leave_the_draft_alone(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("kaun kaun se retailers hain")
    page = live.responses["list_customers"][-1]["data"]
    assert len(page["customers"]) == 3 and page["has_more"] is True
    again = turn("nahi, chhe bag")
    assert "total Rs 2,520. Confirm karun?" in shown(again)
    ws.send_json({"type": "stop"})


def test_typed_an_unusual_quantity_is_asked_about_then_moves_on_to_approval(session) -> None:
    ws, live, project, turn = session
    first = turn("Sharma ji sau bag atta")
    data = live.responses["draft_order"][-1]["data"]
    assert data["confirm_quantity"] == ["Atta 10 kg bag"] and "speak" not in data
    assert "Atta 10 kg bag" in shown(first) and "quantity" in shown(first).lower()
    turn("haan sau bag hi")
    data = live.responses["draft_order"][-1]["data"]
    assert "confirm_quantity" not in data and data["requires_approval"] is True
    assert "request_approval" in data["next"]
    ws.send_json({"type": "stop"})


def test_typed_a_tool_outside_the_mcp_set_is_refused(session) -> None:
    ws, live, project, turn = session
    turn("purana tool")
    assert live.responses["update_order"][-1]["ok"] is False
    ws.send_json({"type": "stop"})


def test_typed_next_order_after_a_commit_is_a_fresh_order(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    reply = turn("Verma ji do bag")
    assert "Verma Mart: 2 bag Atta 10 kg bag, total Rs 840." in shown(reply)
    ws.send_json({"type": "stop"})


def test_typed_a_vague_cancel_is_offered_and_the_next_yes_undoes_that_order(session) -> None:
    ws, live, project, turn = session
    turn(FIRST)
    turn("haan")
    offer = turn("dono order cancel kar do")
    assert "undone" not in shown(offer).lower()
    assert not [e for e in offer if e.get("status") == "undone"]
    done = turn("हां, कर दो")
    assert [e for e in done if e.get("type") == "order.update" and e.get("status") == "undone"]
    ws.send_json({"type": "stop"})


# ---- voice -----------------------------------------------------------------------------------


def event(**kwargs):
    return types.LiveServerMessage(server_content=types.LiveServerContent(**kwargs))


def tool(call_id, name, **kwargs):
    return types.LiveServerMessage(
        tool_call=types.LiveServerToolCall(
            function_calls=[types.FunctionCall(id=call_id, name=name, args=kwargs)]
        )
    )


def transcribed(text):
    return event(input_transcription=types.Transcription(text=text, finished=True))


async def voice_session():
    from app.agent.voice import VoiceSession, voice_lexicon
    from app.engine.drafts import OrderEngine
    from tests.test_engine_core import FixtureErp

    erp = FixtureErp()
    engine = OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="voice",
        draft_id="draft",
        route=4,
        emit_trace=Mock(),
    )
    session = VoiceSession(
        AsyncMock(),
        engine,
        AsyncMock(),
        voice_lexicon(engine, erp.list_customers(), erp.list_skus()),
        mcp=True,
    )
    session.snr = 20
    await session.host.start()
    return session


def responses(session):
    return [
        r.response
        for call in session.live.send_tool_response.await_args_list
        for r in call.kwargs["function_responses"]
    ]


async def test_voice_draft_order_reads_back_through_the_mcp_server() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("Sharma ji ke liye paanch bag das kilo atta"))
        await session.on_message(tool("u1", "draft_order", **order(5)))
        assert session.turn.readback[2] == (
            "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."
        )
        sent = [c.args[0] for c in session.ws.send_json.await_args_list]
        assert any(e.get("type") == "draft.update" and e["draft"]["total"] == 2100 for e in sent)
        assert responses(session)[-1]["data"]["speak"].startswith("Sharma General Store")
    finally:
        await session.host.stop()


async def test_voice_a_read_question_goes_through_the_server_and_changes_nothing() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("kaun kaun se retailers hain"))
        await session.on_message(tool("q1", "list_customers", limit=2))
        assert len(responses(session)[-1]["data"]["customers"]) == 2
        assert session.engine.draft is None
    finally:
        await session.host.stop()


async def test_voice_confirm_needs_the_gateways_yes_not_the_models_word() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("Sharma ji paanch bag das kilo atta"))
        await session.on_message(tool("u1", "draft_order", **order(5)))
        await session.on_message(event(turn_complete=True))
        await session.on_message(transcribed("confirm kar do"))
        await session.on_message(tool("c1", "confirm_order", rep_confirmed=True))
        assert responses(session)[-1]["code"] == "NO_USER_CONFIRMATION"
        # The host's own gate refuses too, whatever the gateway's pre-check did.
        assert session._mcp_gate("confirm_order", {"rep_confirmed": True})["code"] == (
            "NO_USER_CONFIRMATION"
        )
        session.turn.confirmed = True
        from app.mcp.server import ALLOW

        # A yes stands only for the draft version the rep heard read back.
        draft = session.engine.draft
        session.turn.confirmed_for = (draft.id, draft.version)
        assert session._mcp_gate("confirm_order", {"rep_confirmed": True}) is ALLOW
        session.turn.confirmed_for = (draft.id, draft.version + 1)
        assert session._mcp_gate("confirm_order", {"rep_confirmed": True}) is not ALLOW
    finally:
        await session.host.stop()


async def test_voice_a_junk_turn_blocks_every_tool_even_with_mcp() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("¿Qué hora es?"))
        await session.on_message(tool("u1", "draft_order", **order(5)))
        assert responses(session)[-1]["ok"] is False and session.engine.draft is None
    finally:
        await session.host.stop()


async def test_voice_a_yes_does_not_survive_a_changed_draft_in_the_same_turn() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("Sharma ji paanch bag das kilo atta"))
        await session.on_message(tool("u1", "draft_order", **order(5)))
        draft = session.engine.draft
        session.shown_readback = (draft.id, draft.version)
        await session.on_message(event(turn_complete=True))
        await session.on_message(transcribed("haan"))
        assert session.turn.confirmed is True
        batch = types.LiveServerMessage(
            tool_call=types.LiveServerToolCall(
                function_calls=[
                    types.FunctionCall(id="a", name="draft_order", args=order(6)),
                    types.FunctionCall(id="b", name="confirm_order", args={"rep_confirmed": True}),
                ]
            )
        )
        await session.on_message(batch)
        by_id = {
            r.id: r.response
            for c in session.live.send_tool_response.await_args_list
            for r in c.kwargs["function_responses"]
        }
        assert by_id["a"]["ok"] is True
        # The gate refused it (the engine, with no storage here, would answer INTERNAL_ERROR).
        assert by_id["b"]["code"] == "NO_USER_CONFIRMATION"
    finally:
        await session.host.stop()


async def test_voice_narration_before_the_read_back_does_not_void_it() -> None:
    session = await voice_session()
    try:
        await session.on_message(transcribed("Sharma ji paanch bag das kilo atta"))
        await session.on_message(tool("u1", "draft_order", **order(5)))
        speak = session.turn.readback[2]
        await session.on_message(
            event(
                model_turn=types.Content(
                    parts=[types.Part(inline_data=types.Blob(data=bytes(2), mime_type="audio/pcm"))]
                ),
                output_transcription=types.Transcription(
                    text=f"Ek second, check karta hoon. {speak} Confirm karun?"
                ),
                turn_complete=True,
            )
        )
        draft = session.engine.draft
        assert session.shown_readback == (draft.id, draft.version)
    finally:
        await session.host.stop()
