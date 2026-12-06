"""D-82: the evidence window holds the rep's last three turns, whether or not the model called a
tool on them. In the phone test the rep said "25 kilo for Sharma ji" and "5 kilo wale" with no tool
call; the later order then had no spoken evidence and no read-back, so "haan" confirmed nothing."""

import pytest

from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.packs import load_pack
from tests.test_claim_guard import said, transcribed, typed_session, voice_session
from tests.test_engine_core import NOW, FixtureErp, discard_trace

SHARMA = {"customer": {"query": "Sharma ji"}}


def make() -> OrderEngine:
    return OrderEngine(
        FixtureErp(),
        load_pack("distributor_orders"),
        session_id="heard",
        draft_id="DR-HEARD",
        route=4,
        clock=lambda: NOW,
        emit_trace=discard_trace,
    )


def turn(n: int, text: str) -> SpeechEvidence:
    return SpeechEvidence(transcript=text, turn_id=f"t{n}", typed=False, snr_db=20.0)


def atta(qty: int, **extra: object) -> dict[str, object]:
    return {
        **SHARMA,
        "items": [{"unit": "bag", "qty": qty, "sku": {"query": "5 kilo atta"}, **extra}],
    }


def test_numbers_said_on_turns_without_a_tool_call_back_a_calculation() -> None:
    engine = make()
    for n, text in enumerate(["25 किलो फॉर शर्मा जी।", "5 किलो वाले।"], 1):
        engine.hear(turn(n, text))
    current = turn(3, "आटा।")
    engine.hear(current)
    result = engine.update_order(atta(5, basis="25 kg / 5 kg bag"), evidence=current)
    assert result.data.lines[0].status == "ok" and result.data.lines[0].basis == "25 divided by 5"
    assert result.data.speak is not None and "calculated from 25 divided by 5" in result.data.speak


def test_words_said_earlier_still_back_the_retailer_product_and_quantity() -> None:
    engine = make()
    engine.hear(turn(1, "Sharma ji ke liye"))
    engine.hear(turn(2, "5 bag 5 kilo atta"))
    current = turn(3, "5 बैग 5 किलो के।")
    engine.hear(current)
    result = engine.update_order(atta(5), evidence=current)
    assert result.data.low_confidence_slots == []
    assert result.data.speak == "Sharma General Store: 5 bag Atta 5 kg bag, total Rs 1,100."


def test_only_the_last_six_turns_count() -> None:
    engine = make()
    texts = ["25 kilo Sharma ji", "haan", "theek hai", "achha", "5 kilo wale", "ok", "atta"]
    for n, text in enumerate(texts, 1):
        engine.hear(turn(n, text))
    result = engine.update_order(atta(5, basis="25 kg / 5 kg bag"), evidence=turn(7, "atta"))
    assert result.data.lines[0].status == "unbound_qty"  # the 25 was said seven turns ago


def test_a_turn_without_words_or_seen_twice_is_not_added() -> None:
    engine = make()
    engine.hear(turn(1, ""))
    engine.hear(turn(2, "5 kilo atta"))
    engine.hear(turn(2, "5 kilo atta"))
    assert [e.turn_id for e in engine.heard] == ["t2"]


@pytest.mark.asyncio
async def test_voice_remembers_each_final_turn_and_leaves_noise_out() -> None:
    session, _ws, _live, engine = voice_session()
    await session.on_message(transcribed("Sharma ji 6 bag atta"))
    await session.on_message(said("Kaunsa atta?"))
    await session.on_message(transcribed("¿Qué hora es?"))
    assert [e.transcript for e in engine.heard] == ["Sharma ji 6 bag atta"]


@pytest.mark.asyncio
async def test_typed_remembers_each_turn_too() -> None:
    session, _ws, engine = typed_session("Kaunsa atta?")
    await session._turn("25 kilo Sharma ji")
    assert [e.transcript for e in engine.heard] == ["25 kilo Sharma ji"]


def test_the_prompt_never_lets_the_model_ask_for_confirmation_on_its_own_words() -> None:
    from datetime import datetime

    from app.agent.prompt import build_prompt, catalog_block

    prompt = build_prompt(
        load_pack("distributor_orders"),
        datetime(2026, 12, 1, 20),
        "Sharma General Store",
        catalog=catalog_block([], []),
    )
    assert 'Ask "Confirm karun?" only straight after speaking data.speak' in prompt
    assert "Devanagari" in prompt  # Hindi written in either script is not unclear audio
