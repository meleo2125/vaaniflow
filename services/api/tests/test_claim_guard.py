"""P-9: a false completion claim is flagged, traced and corrected; a true one is left alone."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai import types

from app.agent.approval_bridge import ApprovalBridge
from app.agent.voice import VoiceSession, voice_lexicon
from app.engine.drafts import OrderEngine
from app.gateway import TypedSession
from app.packs import load_pack
from tests.test_engine_core import FixtureErp

CLAIM = "Aapka order confirm ho gaya hai."


def real_engine() -> OrderEngine:
    engine = OrderEngine(
        FixtureErp(),
        load_pack("distributor_orders"),
        session_id="claims",
        draft_id="draft",
        route=4,
    )
    engine.emit_trace = Mock()  # the engine wraps its sink, so replace it to read the calls
    return engine


def flagged(engine: OrderEngine) -> list[tuple]:
    return [c.args for c in engine.emit_trace.call_args_list if c.args[3] == "claim_blocked"]


def sent(ws: AsyncMock) -> list[dict]:
    return [c.args[0] for c in ws.send_json.await_args_list if c.args]


def event(**kwargs):
    return types.LiveServerMessage(server_content=types.LiveServerContent(**kwargs))


def said(text: str):
    return event(
        output_transcription=types.Transcription(text=text),
        turn_complete=True,
        interaction_status=types.InteractionStatus.IDLE,
    )


# --- engine ----------------------------------------------------------------------------------
def test_engine_traces_a_claim_no_tool_result_supports() -> None:
    engine = real_engine()
    claim = engine.check_claim(CLAIM, "turn-1")
    assert claim is not None and claim.kind == "placed"
    [trace] = flagged(engine)
    assert trace[:2] == ("claims", "error") and trace[2] == "rule"
    assert trace[4:6] == ("error", 0)
    assert trace[6] == {"kind": "placed", "phrase": claim.phrase, "turn_id": "turn-1"}


def test_a_failed_tool_call_does_not_back_a_claim() -> None:
    engine = real_engine()
    assert not engine.confirm_order({"rep_confirmed": True}).ok  # no draft, nothing to commit
    assert engine.check_claim(CLAIM, "turn-1") is not None


def test_a_recorded_confirm_backs_the_claim_and_leaves_no_trace() -> None:
    engine = real_engine()
    engine.claims.record("confirm_order", ok=True)
    assert engine.check_claim(CLAIM, "turn-1") is None
    assert flagged(engine) == []


# --- typed gateway ---------------------------------------------------------------------------
class TypedLive:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.send_client_content = AsyncMock()
        self.send_tool_response = AsyncMock()

    async def receive(self) -> AsyncIterator[types.LiveServerMessage]:
        yield said(self.reply)


def typed_session(reply: str) -> tuple[TypedSession, AsyncMock, OrderEngine]:
    ws, engine = AsyncMock(), real_engine()
    session = TypedSession(ws, engine, TypedLive(reply), Mock(spec=ApprovalBridge))  # type: ignore[arg-type]
    return session, ws, engine


@pytest.mark.asyncio
async def test_typed_false_claim_never_reaches_the_rep_as_fact() -> None:
    session, ws, engine = typed_session(CLAIM)
    await session._turn("Sharma ji ka order")
    events = sent(ws)
    [error] = [e for e in events if e["type"] == "error"]
    assert error["code"] == "FALSE_COMPLETION_CLAIM"
    [reply] = [e["text"] for e in events if e["type"] == "transcript.agent"]
    assert "nahi" in reply and "confirm ho gaya" not in reply
    assert len(flagged(engine)) == 1
    assert events[-1] == {"type": "state", "value": "listening"}


@pytest.mark.asyncio
async def test_typed_false_cancel_claim_says_the_order_is_still_confirmed() -> None:
    session, ws, engine = typed_session("Order cancel kar diya gaya hai.")
    engine.claims.record("confirm_order", ok=True)
    await session._turn("order ka kya hua")
    [reply] = [e["text"] for e in sent(ws) if e["type"] == "transcript.agent"]
    assert "cancel nahi hua" in reply and "confirmed" in reply


@pytest.mark.asyncio
async def test_typed_claim_backed_by_a_tool_result_passes_unchanged() -> None:
    session, ws, engine = typed_session(CLAIM)
    engine.claims.record("confirm_order", ok=True)
    await session._turn("haan")
    events = sent(ws)
    assert not [e for e in events if e["type"] == "error"]
    assert [e["text"] for e in events if e["type"] == "transcript.agent"] == [CLAIM]
    assert flagged(engine) == []


@pytest.mark.asyncio
async def test_typed_question_and_ordinary_replies_are_not_flagged() -> None:
    session, ws, engine = typed_session("Sharma General Store: 8 bag Atta. Confirm karun?")
    await session._turn("Sharma ji ke yahan 8 bag atta")
    assert not [e for e in sent(ws) if e["type"] == "error"]
    assert flagged(engine) == []


# --- voice -----------------------------------------------------------------------------------
def voice_session() -> tuple[VoiceSession, AsyncMock, AsyncMock, OrderEngine]:
    engine = real_engine()
    erp = FixtureErp()
    ws, live = AsyncMock(), AsyncMock()
    session = VoiceSession(ws, engine, live, voice_lexicon(engine, erp.list_customers(), []))
    session.snr = 20
    return session, ws, live, engine


def transcribed(text: str):
    return event(input_transcription=types.Transcription(text=text, finished=True))


async def settle(session: VoiceSession) -> None:
    await asyncio.gather(*session.background)


@pytest.mark.asyncio
async def test_voice_false_claim_is_flagged_traced_and_corrected_once() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    await settle(session)
    [error] = [e for e in sent(ws) if e["type"] == "error"]
    assert error["code"] == "FALSE_COMPLETION_CLAIM"
    assert len(flagged(engine)) == 1
    live.send_client_content.assert_awaited_once()
    text = live.send_client_content.await_args.kwargs["turns"].parts[0].text
    assert text.startswith("SYSTEM EVENT: you said the order is done but no confirm_order")
    assert "NOT placed" in text
    assert session.turn.correction


@pytest.mark.asyncio
async def test_voice_correction_turn_that_repeats_the_claim_is_flagged_not_corrected_again() -> (
    None
):
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    await settle(session)
    await session.on_message(said("Theek hai, order confirm ho gaya hai."))
    await settle(session)
    assert len(flagged(engine)) == 2
    assert len([e for e in sent(ws) if e["type"] == "error"]) == 2
    live.send_client_content.assert_awaited_once()


@pytest.mark.asyncio
async def test_voice_honest_correction_turn_is_not_flagged() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    await settle(session)
    await session.on_message(said("Maaf kijiye, order abhi place nahi hua."))
    assert len(flagged(engine)) == 1
    assert not session.turn.correction


@pytest.mark.asyncio
async def test_voice_claim_after_a_successful_confirm_is_left_alone() -> None:
    session, ws, live, engine = voice_session()
    engine.claims.record("confirm_order", ok=True)
    await session.on_message(transcribed("haan"))
    await session.on_message(said(CLAIM))
    await settle(session)
    assert not [e for e in sent(ws) if e["type"] == "error"]
    live.send_client_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_voice_read_back_question_is_not_a_claim() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said("Sharma General Store: 6 bag Atta. Order confirm karun?"))
    await settle(session)
    assert flagged(engine) == []
    live.send_client_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_voice_correction_is_dropped_when_a_confirm_made_the_claim_true() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    # The rep says yes at once and the order really is confirmed before the correction runs.
    engine.claims.record("confirm_order", ok=True)
    await settle(session)
    assert len(flagged(engine)) == 1
    live.send_client_content.assert_not_awaited()


@pytest.mark.asyncio
async def test_voice_correction_states_the_status_at_the_moment_it_is_sent() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    engine.claims.record("undo_order", ok=True)
    await settle(session)
    text = live.send_client_content.await_args.kwargs["turns"].parts[0].text
    assert "the last order in this session was cancelled" in text


@pytest.mark.asyncio
async def test_closing_the_voice_session_cancels_a_pending_correction() -> None:
    session, ws, live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said(CLAIM))
    session.turn.input_parts.append("the rep is talking again")  # keeps the correction waiting
    await asyncio.sleep(0.01)
    live.send_client_content.assert_not_awaited()
    assert session.background
    await session.close()
    assert not session.background
