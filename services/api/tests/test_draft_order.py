"""draft_order: the whole order in one call, ids from the ERP, no transcript veto."""

# ruff: noqa: F811

from datetime import timedelta

import pytest

from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from tests.test_engine_core import ATTA, NOW, PARLE, FixtureErp, discard_trace, engine, erp  # noqa: F401
from tests.test_order_commit import Scenario, scenario  # noqa: F401

SHARMA = "C-001"


def order(customer: str = SHARMA, *lines: tuple[str, int]) -> dict:
    return {
        "customer_id": customer,
        "lines": [{"sku_id": sku, "qty": qty} for sku, qty in (lines or [(ATTA, 5)])],
    }


def test_a_valid_order_is_checked_and_read_back_in_one_call(engine: OrderEngine) -> None:
    result = engine.draft_order(order())
    assert result.ok and result.code == "OK"
    data = result.data
    assert data.version == 1 and data.state == "readback_pending"
    assert data.customer.customer_id == SHARMA and data.customer.name == "Sharma General Store"
    assert data.total == 2100 and data.blocked is False and data.requires_approval is False
    assert data.speak == "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100."
    assert engine.draft is not None and engine.draft.readback_version == 1


def test_a_transcript_that_disagrees_never_blocks_the_read_back(
    engine: OrderEngine,
) -> None:
    events: list[tuple] = []
    engine.emit_trace = lambda *event: events.append(event)
    heard = SpeechEvidence("आटे के पांच", 6, "turn-1", {}, typed=False)
    result = engine.draft_order(order(), evidence=heard)
    assert result.ok and result.data.speak is not None
    assert engine.draft.validation.low_confidence_slots == []
    assert result.data.notes and "Sharma" in " ".join(result.data.notes)
    mismatch = [e for e in events if e[3] == "transcript_mismatch"]
    assert len(mismatch) == 1 and mismatch[0][4] == "warn"


def test_a_matching_transcript_adds_no_note(engine: OrderEngine) -> None:
    heard = SpeechEvidence("Sharma ji 5 bag das kilo atta", 20, "turn-1", {})
    result = engine.draft_order(order(), evidence=heard)
    assert result.ok and result.data.speak and not result.data.notes


@pytest.mark.parametrize(
    ("proposal", "code"),
    [
        (order("C-999"), "NOT_FOUND"),
        (order(SHARMA, ("SKU-NOPE", 1)), "NOT_FOUND"),
        (order(SHARMA, (ATTA, 100000)), "INVALID_STATE"),
        (order(SHARMA, (ATTA, 1), (ATTA, 2)), "INVALID_STATE"),
        ({"customer_id": SHARMA, "lines": []}, "INVALID_STATE"),
        (
            {"customer_id": SHARMA, "lines": [{"sku_id": ATTA, "qty": 1, "price": 1}]},
            "INVALID_STATE",
        ),
        ({"customer_id": SHARMA, "lines": [{"sku_id": ATTA, "qty": 0}]}, "INVALID_STATE"),
        ({"customer_id": "Sharma ji", "lines": [{"sku_id": "atta", "qty": 1}]}, "NOT_FOUND"),
    ],
)
def test_ids_must_exist_and_quantities_must_be_whole_and_in_range(
    engine: OrderEngine, proposal: dict, code: str
) -> None:
    result = engine.draft_order(proposal)
    assert not result.ok and result.code == code
    assert engine.draft is None


def test_a_line_without_a_quantity_names_the_item_to_ask_about(engine: OrderEngine) -> None:
    result = engine.draft_order({"customer_id": SHARMA, "lines": [{"sku_id": ATTA}]})
    assert not result.ok and result.data.missing_quantity_sku_ids == [ATTA]


def test_sending_the_same_order_again_keeps_the_version_and_the_read_back(
    engine: OrderEngine,
) -> None:
    first = engine.draft_order(order())
    again = engine.draft_order(order())
    assert again.data.version == first.data.version == 1
    assert again.data.speak == first.data.speak
    assert engine.draft.readback_version == 1


def test_a_changed_order_is_a_new_version_with_its_own_read_back(engine: OrderEngine) -> None:
    engine.draft_order(order())
    changed = engine.draft_order(order(SHARMA, (ATTA, 6)))
    assert changed.data.version == 2 and "6 bag Atta" in changed.data.speak
    assert engine.draft.readback_version == 2
    two_lines = engine.draft_order(order(SHARMA, (ATTA, 6), (PARLE, 2)))
    assert two_lines.data.version == 3 and len(two_lines.data.lines) == 2


def test_an_order_that_needs_the_owner_is_not_read_back(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    erp.documents["skus"]["SKU-OIL-1"].update(price=550, stock=100)
    engine.record_user_turn("Patel ji 100 case tel")
    engine.draft_order(order("C-007", ("SKU-OIL-1", 100)))
    engine.record_user_turn("haan sau")  # the unusual quantity is confirmed first
    result = engine.draft_order(order("C-007", ("SKU-OIL-1", 100)))
    assert result.ok and result.data.requires_approval is True and result.data.speak is None
    assert "ORDER_VALUE_HIGH" in [issue.code for issue in result.data.issues]
    assert "request_approval" in result.data.next


def test_a_blocked_order_is_explained_not_read_back(engine: OrderEngine) -> None:
    result = engine.draft_order(order("C-005"))
    assert result.ok and result.data.blocked is True and result.data.speak is None
    assert "CUSTOMER_ON_HOLD" in [issue.code for issue in result.data.issues]


def test_stock_is_checked_against_the_erp(engine: OrderEngine) -> None:
    result = engine.draft_order(order(SHARMA, ("SKU-MAGGI-12", 10)))
    assert result.ok and result.data.blocked is True and result.data.speak is None


def test_an_unusual_quantity_is_asked_about_before_anything_else(engine: OrderEngine) -> None:
    engine.record_user_turn("Sharma ji 100 bag atta")
    first = engine.draft_order(order(SHARMA, (ATTA, 100)))
    assert first.ok and first.data.requires_approval and first.data.speak is None
    assert "QTY_ANOMALY" in [issue.code for issue in first.data.issues]
    assert "confirm the quantity" in first.data.next.lower()
    assert first.data.confirm_quantity == ["Atta 10 kg bag"]
    # The same words resent within the same rep turn are not the rep repeating it.
    resent = engine.draft_order(order(SHARMA, (ATTA, 100)))
    assert "confirm the quantity" in resent.data.next.lower()


def test_the_rep_repeating_the_quantity_in_a_later_turn_moves_on_to_approval(
    engine: OrderEngine,
) -> None:
    engine.record_user_turn("Sharma ji 100 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 100)))
    engine.record_user_turn("haan, sau bag hi")
    again = engine.draft_order(order(SHARMA, (ATTA, 100)))
    assert again.data.version == 1 and again.data.requires_approval is True
    assert "request_approval" in again.data.next and again.data.speak is None
    assert engine.approval_offer is not None


def test_what_the_rep_said_counts_even_when_the_gateway_records_no_confirmation(
    engine: OrderEngine,
) -> None:
    # The gateways record "" for any turn that is not a yes to a read-back; the words still count.
    engine.record_user_turn("", heard="Sharma ji 100 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 100)))
    engine.record_user_turn("", heard="")  # noise
    assert asks_to_confirm(engine.draft_order(order(SHARMA, (ATTA, 100))))
    engine.record_user_turn("", heard="haan sau bag hi")
    assert not asks_to_confirm(engine.draft_order(order(SHARMA, (ATTA, 100))))


def test_changing_the_anomalous_quantity_starts_the_check_again(engine: OrderEngine) -> None:
    engine.record_user_turn("Sharma ji 100 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 100)))
    engine.record_user_turn("nahi 120")
    other = engine.draft_order(order(SHARMA, (ATTA, 120)))
    assert other.data.version == 2 and "confirm the quantity" in other.data.next.lower()


def asks_to_confirm(result) -> bool:
    return "confirm the quantity" in (result.data.next or "").lower()


def test_adding_another_line_is_not_the_rep_confirming_the_quantity(engine: OrderEngine) -> None:
    engine.record_user_turn("Sharma ji 100 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 100)))
    engine.record_user_turn("aur Parle-G do case")
    result = engine.draft_order(order(SHARMA, (ATTA, 100), (PARLE, 2)))
    assert asks_to_confirm(result)


def test_noise_or_a_no_is_not_the_rep_confirming_the_quantity(engine: OrderEngine) -> None:
    engine.record_user_turn("Sharma ji 100 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 100)))
    for turn in ("", "nahi", "Parle-G kitna hai"):
        engine.record_user_turn(turn)
        assert asks_to_confirm(engine.draft_order(order(SHARMA, (ATTA, 100)))), turn


def test_a_yes_or_the_number_said_again_confirms_the_quantity(engine: OrderEngine) -> None:
    for said in ("haan", "sau bag", "100"):
        fresh = OrderEngine(
            engine.erp,
            engine.pack,
            session_id="t",
            draft_id="DR-1",
            route=4,
            clock=lambda: NOW,
            emit_trace=discard_trace,
        )
        fresh.record_user_turn("Sharma ji 100 bag atta")
        fresh.draft_order(order(SHARMA, (ATTA, 100)))
        fresh.record_user_turn(said)
        assert not asks_to_confirm(fresh.draft_order(order(SHARMA, (ATTA, 100)))), said


def test_a_confirmed_quantity_for_one_retailer_does_not_carry_to_another(
    engine: OrderEngine,
) -> None:
    engine.record_user_turn("Sharma ji 150 bag atta")
    engine.draft_order(order(SHARMA, (ATTA, 150)))
    engine.record_user_turn("haan")
    assert not asks_to_confirm(engine.draft_order(order(SHARMA, (ATTA, 150))))
    engine.record_user_turn("Gupta ji ko bhi 150 bag atta")
    assert asks_to_confirm(engine.draft_order(order("C-003", (ATTA, 150))))


def test_a_read_back_is_withdrawn_when_the_order_stops_being_clean(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    first = engine.draft_order(order())
    assert first.data.speak and engine.draft.readback_version == 1
    erp.documents["customers"][SHARMA]["status"] = "hold"
    again = engine.draft_order(order())
    assert again.data.blocked is True and again.data.speak is None
    assert again.data.state == "validated" and "Speak the speak" not in again.data.next
    assert engine.draft.readback_version is None and engine.draft.readback_at is None


def test_a_read_back_is_withdrawn_when_the_order_now_needs_approval(
    engine: OrderEngine, erp: FixtureErp
) -> None:
    assert engine.draft_order(order()).data.speak
    erp.documents["customers"][SHARMA]["outstanding"] = 10_000_000
    again = engine.draft_order(order())
    assert again.data.requires_approval is True and again.data.speak is None
    assert engine.draft.readback_version is None


def test_reads_do_not_open_a_draft(engine: OrderEngine) -> None:
    engine.find_customer("Sharma ji")
    engine.find_sku("atta")
    engine.list_customers()
    assert engine.draft is None


# --- commit path (Firestore emulator) -------------------------------------------------------


def test_confirm_needs_the_read_back_and_a_later_yes(scenario: Scenario) -> None:  # noqa: F811
    rep = scenario.engine
    rep.record_user_turn("Sharma ji 5 bag atta")
    result = rep.draft_order(order())
    assert result.ok and result.data.speak
    early = rep.confirm_order({"rep_confirmed": True})
    assert not early.ok and early.code == "NO_USER_CONFIRMATION"
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    done = rep.confirm_order({"rep_confirmed": True})
    assert done.ok and done.code == "OK" and done.data.total == 2100
    assert scenario.records("orders")[done.data.order_id]["status"] == "confirmed"
    assert rep.claims.status is not None


def test_a_resent_order_after_the_read_back_still_needs_the_yes(
    scenario: Scenario,  # noqa: F811
) -> None:
    rep = scenario.engine
    rep.draft_order(order())
    rep.draft_order(order())
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    assert rep.confirm_order({"rep_confirmed": True}).ok


def test_an_edited_order_cannot_use_the_old_read_back(scenario: Scenario) -> None:  # noqa: F811
    rep = scenario.engine
    rep.draft_order(order())
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    rep.draft_order(order(SHARMA, (ATTA, 6)))
    stale = rep.confirm_order({"rep_confirmed": True})
    assert not stale.ok and stale.code == "NO_USER_CONFIRMATION"
    assert not scenario.records("ledger")


def test_the_next_order_after_a_commit_gets_a_fresh_version_and_order_id(
    scenario: Scenario,  # noqa: F811
) -> None:
    rep = scenario.engine

    def place(customer: str, qty: int) -> str:
        rep.draft_order(order(customer, (ATTA, qty)))
        scenario.now += timedelta(seconds=1)
        rep.record_user_turn("haan")
        done = rep.confirm_order({"rep_confirmed": True})
        assert done.ok and done.code == "OK"
        scenario.now += timedelta(minutes=45)
        return done.data.order_id

    first = place(SHARMA, 5)
    second = place("C-004", 2)
    assert first != second and rep.draft is None


def test_undo_then_the_same_retailer_amends_the_old_order(scenario: Scenario) -> None:  # noqa: F811
    rep = scenario.engine
    rep.draft_order(order())
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    old = rep.confirm_order({"rep_confirmed": True}).data.order_id
    assert rep.undo_order({}).ok
    rep.draft_order(order(SHARMA, (ATTA, 6)))
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    new = rep.confirm_order({"rep_confirmed": True}).data.order_id
    orders = scenario.records("orders")
    assert orders[new]["replaces"] == old and orders[old]["replaced_by"] == new


def test_undo_then_a_different_retailer_is_not_an_amendment(scenario: Scenario) -> None:  # noqa: F811
    rep = scenario.engine
    rep.draft_order(order())
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    old = rep.confirm_order({"rep_confirmed": True}).data.order_id
    assert rep.undo_order({}).ok
    rep.draft_order(order("C-004", (ATTA, 2)))
    scenario.now += timedelta(seconds=1)
    rep.record_user_turn("haan")
    new = rep.confirm_order({"rep_confirmed": True}).data.order_id
    orders = scenario.records("orders")
    assert "replaces" not in orders[new] and "replaced_by" not in orders[old]
