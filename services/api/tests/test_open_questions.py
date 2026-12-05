"""D-77: the voice gate keeps noise out but lets an ordinary question reach the model."""

from unittest.mock import AsyncMock, Mock

import pytest

from app.agent.live import live_config, model_tools
from app.agent.voice import VoiceSession, is_junk
from app.packs import load_pack

LEXICON = {"sharma", "bag", "kg", "atta"}
QUESTION_WORDS = frozenset(load_pack("distributor_orders").open_question_words)


@pytest.mark.parametrize(
    "text",
    [
        "what other retailers do we have",
        "aur kaun kaun se retailers hain",
        "kitna stock bacha hai",
        "yeh kya hai",
        "25 kg ko kitne bag hote hain",
        "வேறு கடைகள் என்ன இருக்கு",
    ],
)
def test_an_ordinary_question_is_not_junk(text: str) -> None:
    assert is_junk(text, LEXICON, 20, open_words=3, question_words=QUESTION_WORDS) is False


@pytest.mark.parametrize(
    ("text", "snr"),
    [
        ("¿Qué hora es?", 20),
        ("Certo. Então, pode vender 10 kg de hortelã.", 20),
        ("what other retailers do we have", 4.9),  # room noise still wins
        ("thank you", 20),  # too short to be a question
        ("hello there", 20),
        ("thanks for watching", 20),  # three words, no question
        ("you you you", 20),
        ("ok ok ok ok", 20),
        ("Esto es una prueba", 20),  # Latin-script Spanish, no diacritic to catch it
        ("a", 20),
    ],
)
def test_noise_wrong_language_and_fragments_are_still_junk(text: str, snr: float) -> None:
    assert is_junk(text, LEXICON, snr, open_words=3, question_words=QUESTION_WORDS) is True


def test_without_an_open_question_rule_the_old_vocabulary_gate_applies() -> None:
    assert is_junk("what other retailers do we have", LEXICON, 20) is True


def test_the_gate_threshold_and_question_words_come_from_the_pack() -> None:
    for pack_id in ("distributor_orders", "delivery_cod"):
        pack = load_pack(pack_id)
        assert pack.open_question_min_words == 3
        assert {"kya", "kitna", "what", "which"} <= set(pack.open_question_words)


def test_a_voice_question_reaches_the_model_with_evidence() -> None:
    engine = Mock()
    engine.pack = load_pack("distributor_orders")
    session = VoiceSession(AsyncMock(), engine, AsyncMock(), LEXICON)
    evidence = session._order_evidence("what other retailers do we have")
    assert evidence is not None and evidence.transcript == "what other retailers do we have"


def test_a_pack_lists_the_read_tools_the_model_may_call() -> None:
    pack = load_pack("distributor_orders")
    assert pack.read_tools == ["list_customers", "area_pending", "stock_check", "recent_orders"]
    assert load_pack("delivery_cod").read_tools == []
    names = {
        declaration.name for declaration in live_config(pack, "p").tools[0].function_declarations
    }
    assert {"list_customers", "stock_check", "recent_orders", "update_order"} <= names
    assert set(pack.read_tools) <= model_tools(pack)
