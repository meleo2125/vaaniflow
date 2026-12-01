"""D-81: what the rep said and what the agent said are kept in the session's trace events, so a
rehearsal can be read afterwards from /trace."""

import pytest

from tests.test_claim_guard import (
    CLAIM,
    said,
    transcribed,
    typed_session,
    voice_session,
)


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
    assert spoken == {"text": "Sharma General Store: 6 bag Atta. Confirm karun?"}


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
