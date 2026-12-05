"""D-81: what the rep said and what the agent said are kept in the session's trace events, so a
rehearsal can be read afterwards from /trace."""

import pytest

from app.engine.trace import conversation_detail
from tests.test_claim_guard import (
    CLAIM,
    said,
    transcribed,
    typed_session,
    voice_session,
)


@pytest.fixture(autouse=True)
def rehearsal_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACE_CONVERSATION", "true")


def logged(engine, name: str) -> list[dict]:
    return [c.args[6] for c in engine.emit_trace.call_args_list if c.args[3] == name]


@pytest.mark.asyncio
async def test_voice_keeps_the_reps_words_and_the_agents_words() -> None:
    session, _ws, _live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said("Sharma General Store: 6 bag Atta. Confirm karun?"))
    [heard] = logged(engine, "transcript_final")
    assert heard["text"] == "Sharma ji 6 bag atta" and heard["chars"] == 20
    [spoken] = logged(engine, "agent_text")
    assert spoken == {
        "chars": 48,
        "text": "Sharma General Store: 6 bag Atta. Confirm karun?",
    }


@pytest.mark.asyncio
async def test_a_turn_the_gate_rejected_is_still_logged_with_its_words() -> None:
    session, _ws, _live, engine = voice_session()
    await session.on_message(transcribed("¿Qué hora es?"))
    assert [h["text"] for h in logged(engine, "transcript_final")] == ["¿Qué hora es?"]
    assert logged(engine, "junk_transcript")


@pytest.mark.asyncio
async def test_typed_session_keeps_both_sides_too() -> None:
    session, _ws, engine = typed_session("Order abhi place nahi hua. Confirm karun?")
    await session._turn("Sharma ji ka order")
    assert [h["text"] for h in logged(engine, "transcript_final")] == ["Sharma ji ka order"]
    assert [a["text"] for a in logged(engine, "agent_text")] == [
        "Order abhi place nahi hua. Confirm karun?"
    ]


@pytest.mark.asyncio
async def test_a_corrected_claim_logs_the_words_the_rep_actually_saw() -> None:
    session, _ws, engine = typed_session(CLAIM)
    await session._turn("Sharma ji ka order")
    [shown] = logged(engine, "agent_text")
    assert "nahi" in shown["text"] and "confirm ho gaya" not in shown["text"]


def test_the_words_are_kept_only_when_conversation_logging_is_switched_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TRACE_CONVERSATION", raising=False)
    assert conversation_detail("Sharma ji 5 bag", speech_end_seen=True) == {
        "chars": 15,
        "speech_end_seen": True,
    }
    monkeypatch.setenv("TRACE_CONVERSATION", "false")
    assert "text" not in conversation_detail("Sharma ji 5 bag")
    monkeypatch.setenv("TRACE_CONVERSATION", "true")
    assert conversation_detail("Sharma ji 5 bag") == {"chars": 15, "text": "Sharma ji 5 bag"}


@pytest.mark.asyncio
async def test_by_default_the_trace_keeps_only_character_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TRACE_CONVERSATION", raising=False)
    session, _ws, _live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said("Sharma General Store: 6 bag Atta. Confirm karun?"))
    for name in ("transcript_final", "agent_text"):
        [detail] = logged(engine, name)
        assert "text" not in detail and detail["chars"] > 0
    typed, _ws2, typed_engine = typed_session("Confirm karun?")
    await typed._turn("Sharma ji ka order")
    assert all(
        "text" not in d for n in ("transcript_final", "agent_text") for d in logged(typed_engine, n)
    )
