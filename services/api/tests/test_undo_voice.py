"""Undo by voice: Hindi phrasing, the latest confirmed order, and a yes to the engine's offer."""

# ruff: noqa: F811
from datetime import timedelta

import pytest

from app.agent.evidence import is_undo_request
from app.engine.drafts import OrderEngine
from tests.test_order_commit import Scenario, scenario  # noqa: F401

ATTA = "SKU-ATTA-10"


@pytest.mark.parametrize(
    "text",
    [
        "undo",
        "wapas karo",
        "cancel karo",
        "वापस करो",
        "कैंसिल कर दो",
        "इसको कैंसिल कर दो",
        "हां, इसको कैंसिल कर दो",
        "cancel kar do",
        "order cancel kar do",
        "ये ऑर्डर कैंसिल करो",
        "wapas kar do",
        "undo karo please",
    ],
)
def test_a_plain_cancel_or_undo_command_is_an_undo_request(text: str) -> None:
    assert is_undo_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "haan",
        "हां, कर दो",
        "cancel mat karo",
        "कैंसिल मत करो",
        "nahi cancel nahi karna",
        "kya cancel kar sakte ho?",
        "क्या वापस बोल सकते हो?",
        "Sharma ji ka order cancel karo",
        "5 bag cancel karo",
        "दोनों कैंसिल कर दो",
        "ye dono order cancel kar do",
        "",
    ],
)
def test_anything_else_is_not_a_direct_undo(text: str) -> None:
    assert not is_undo_request(text)


def place(scenario: Scenario, customer: str, qty: int) -> str:
    engine = scenario.engine
    engine.draft_order({"customer_id": customer, "lines": [{"sku_id": ATTA, "qty": qty}]})
    scenario.now += timedelta(seconds=1)
    engine.record_user_turn("haan")
    done = engine.confirm_order({"rep_confirmed": True})
    assert done.ok and done.code == "OK"
    scenario.now += timedelta(minutes=45)
    return done.data.order_id


def test_undo_with_no_id_takes_the_latest_order_that_is_still_confirmed(
    scenario: Scenario,
) -> None:
    first, second = place(scenario, "C-001", 5), place(scenario, "C-004", 2)
    assert scenario.engine.undo_order({}).data.order_id == second
    again = scenario.engine.undo_order({})
    assert again.ok and again.data.order_id == first
    last = scenario.engine.undo_order({})
    assert not last.ok and last.code in ("NOT_FOUND", "UNDO_NOT_ALLOWED")
    orders = scenario.records("orders")
    assert orders[first]["status"] == orders[second]["status"] == "undone"


def heard(engine: OrderEngine, text: str) -> None:
    engine.record_user_turn("", heard=text)


def test_a_direct_command_undoes_the_latest_order(scenario: Scenario) -> None:
    order = place(scenario, "C-001", 5)
    heard(scenario.engine, "इसको कैंसिल कर दो")
    result = scenario.engine.request_undo("इसको कैंसिल कर दो")
    assert result.ok and result.data.order_id == order


def test_a_vague_request_gets_an_offer_and_the_next_yes_undoes_that_order(
    scenario: Scenario,
) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "ye dono order cancel kar do")
    offer = engine.request_undo("ye dono order cancel kar do")
    assert not offer.ok and offer.code == "NO_USER_CONFIRMATION"
    assert order in offer.data.next and "Rs 2,100" in offer.data.next
    assert scenario.records("orders")[order]["status"] == "confirmed"
    heard(engine, "हां, कर दो")
    done = engine.request_undo("हां, कर दो")
    assert done.ok and done.data.order_id == order
    assert scenario.records("orders")[order]["status"] == "undone"


def test_each_undo_needs_its_own_offer_and_yes(scenario: Scenario) -> None:
    engine = scenario.engine
    first, second = place(scenario, "C-001", 5), place(scenario, "C-004", 2)
    for expected in (second, first):
        heard(engine, "dono cancel kar do")
        assert engine.request_undo("dono cancel kar do").code == "NO_USER_CONFIRMATION"
        heard(engine, "haan")
        assert engine.request_undo("haan").data.order_id == expected
        # The yes was spent: saying it again does not undo anything.
        heard(engine, "haan")
        assert not engine.request_undo("haan").ok


def test_a_yes_with_no_offer_or_a_stale_offer_undoes_nothing(scenario: Scenario) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "haan")
    assert not engine.request_undo("haan").ok
    heard(engine, "cancel kar do kya?")
    engine.request_undo("cancel kar do kya?")  # an offer is made
    heard(engine, "kitna atta bacha hai")  # the rep moved on
    heard(engine, "haan")
    assert not engine.request_undo("haan").ok
    assert scenario.records("orders")[order]["status"] == "confirmed"


def test_noise_is_not_a_yes_to_an_undo_offer(scenario: Scenario) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "ye order hata do")
    engine.request_undo("ye order hata do")
    heard(engine, "")
    assert not engine.request_undo("").ok
    assert scenario.records("orders")[order]["status"] == "confirmed"


def test_nothing_to_undo_says_so(scenario: Scenario) -> None:
    heard(scenario.engine, "cancel karo")
    result = scenario.engine.request_undo("cancel karo")
    assert not result.ok and result.code == "NOT_FOUND"


def test_one_rep_turn_undoes_at_most_one_order(scenario: Scenario) -> None:
    engine = scenario.engine
    first, second = place(scenario, "C-001", 5), place(scenario, "C-004", 2)
    heard(engine, "cancel kar do")
    assert engine.request_undo("cancel kar do").data.order_id == second
    again = engine.request_undo("cancel kar do")  # the model retries on the same turn
    assert not again.ok and again.code == "NO_USER_CONFIRMATION"
    assert scenario.records("orders")[first]["status"] == "confirmed"


def test_a_repeated_plain_cancel_offers_the_older_order_instead_of_undoing_it(
    scenario: Scenario,
) -> None:
    engine = scenario.engine
    first, second = place(scenario, "C-001", 5), place(scenario, "C-004", 2)
    heard(engine, "cancel kar do")
    engine.request_undo("cancel kar do")
    heard(engine, "cancel kar do")
    offer = engine.request_undo("cancel kar do")
    assert not offer.ok and first in offer.data.next
    assert scenario.records("orders")[first]["status"] == "confirmed"
    heard(engine, "haan")
    assert engine.request_undo("haan").data.order_id == first
    assert scenario.records("orders")[second]["status"] == "undone"


def test_no_confirmed_order_left_is_not_found_so_the_cancel_can_reach_a_draft(
    scenario: Scenario,
) -> None:
    place(scenario, "C-001", 5)
    scenario.engine.undo_order({})
    result = scenario.engine.undo_order({})
    assert not result.ok and result.code == "NOT_FOUND"


def test_a_yes_that_confirms_a_new_order_cannot_also_undo_the_offered_one(
    scenario: Scenario,
) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "dono cancel kar do")
    engine.request_undo("dono cancel kar do")
    engine.draft_order({"customer_id": "C-004", "lines": [{"sku_id": ATTA, "qty": 2}]})
    heard(engine, "haan")
    assert not engine.request_undo("haan").ok
    assert scenario.records("orders")[order]["status"] == "confirmed"


def test_a_yes_with_filler_words_does_not_undo(scenario: Scenario) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "dono cancel kar do")
    engine.request_undo("dono cancel kar do")
    heard(engine, "ha ji bhej do")
    assert not engine.request_undo("ha ji bhej do").ok
    assert scenario.records("orders")[order]["status"] == "confirmed"


def test_a_junk_turn_between_the_offer_and_the_yes_does_not_cancel_the_offer(
    scenario: Scenario,
) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "dono cancel kar do")
    engine.request_undo("dono cancel kar do")
    engine.record_user_turn("", junk=True)  # the gateway rejected an unclear turn
    heard(engine, "हां, कर दो")
    assert engine.request_undo("हां, कर दो").data.order_id == order


def test_a_real_turn_between_the_offer_and_the_yes_still_cancels_it(scenario: Scenario) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "dono cancel kar do")
    engine.request_undo("dono cancel kar do")
    heard(engine, "kitna atta bacha hai")
    heard(engine, "हां, कर दो")
    assert not engine.request_undo("हां, कर दो").ok
    assert scenario.records("orders")[order]["status"] == "confirmed"


def test_a_bare_yes_with_no_offer_re_offers_instead_of_dead_ending(scenario: Scenario) -> None:
    engine = scenario.engine
    order = place(scenario, "C-001", 5)
    heard(engine, "हां, कर दो")
    offer = engine.request_undo("हां, कर दो")
    assert not offer.ok and order in offer.data.next
    heard(engine, "हां, कर दो")
    assert engine.request_undo("हां, कर दो").data.order_id == order


@pytest.mark.parametrize("word", ["यस", "यस।", "Yes"])
def test_a_yes_in_devanagari_english_is_a_yes(word: str) -> None:
    from app.agent.evidence import is_affirmative
    from app.agent.voice import is_junk

    assert is_affirmative(word)
    assert not is_junk(word, set(), 20)
