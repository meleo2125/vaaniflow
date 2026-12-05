"""The rep moves on after asking the owner; the owner's answer is saved whenever it comes."""
# ruff: noqa: F811

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.connectors import wa_followup
from app.engine import approvals
from tests.test_approvals import ATTA, PARLE, Session, approve, session  # noqa: F401


def test_approving_commits_the_held_order_with_no_rep_involved(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert approve(session) == "OK"
    order = session.doc("orders", "A-1042")
    assert order["status"] == "confirmed" and order["approval_id"] == "AP-0007"
    assert order["total"] == 12900 and "confirmed_at" in order
    assert session.doc("skus", ATTA)["stock"] == 175 and session.reserved(ATTA) == 0
    assert session.doc("skus", PARLE)["stock"] == 70 and session.reserved(PARLE) == 0
    assert session.doc("customers", "C-001")["outstanding"] == 46500
    assert session.doc("ledger", "A-1042-debit")["amount"] == 12900
    assert session.doc("approvals", "AP-0007")["committed_at"] is not None
    movements = [
        m.to_dict()
        for m in session.client.collection("stock_movements").stream()
        if m.to_dict()["sku_id"] == ATTA
    ]
    assert sum(m["delta"] for m in movements) == -25


def test_the_listener_hears_which_order_was_booked(session: Session) -> None:
    session.golden()
    session.ask_owner()
    approve(session)
    assert session.events == [
        {
            "approval_id": "AP-0007",
            "status": "approved",
            "via": "whatsapp",
            "order_id": "A-1042",
            "order_status": "confirmed",
            "total": 12900,
            "customer": "Sharma General Store",
        }
    ]


def test_a_second_tap_books_nothing_again(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert approve(session) == "OK"
    assert approve(session) == "ALREADY_RESOLVED"
    assert session.doc("skus", ATTA)["stock"] == 175
    assert session.doc("customers", "C-001")["outstanding"] == 46500
    assert len([d for d in session.client.collection("ledger").stream() if "A-1042" in d.id]) == 1


def test_asking_the_owner_hands_the_order_over_and_frees_the_rep(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert session.engine.draft is None
    assert session.engine.slate.customer_id is None and not session.engine.slate.lines
    assert session.doc("approvals", "AP-0007")["status"] == "pending"
    assert session.reserved(ATTA) == 25


def test_ending_the_session_leaves_the_approval_pending(session: Session) -> None:
    session.golden()
    session.ask_owner()
    session.engine.close()
    assert session.doc("approvals", "AP-0007")["status"] == "pending"
    assert session.doc("orders", "A-1042")["status"] == "pending_approval"
    assert session.reserved(ATTA) == 25
    assert approve(session) == "OK"
    assert session.doc("orders", "A-1042")["status"] == "confirmed"
    assert session.doc("skus", ATTA)["stock"] == 175


def test_a_new_order_does_not_withdraw_the_one_waiting_for_the_owner(session: Session) -> None:
    session.golden()
    session.ask_owner()
    result = session.says(
        "Verma ji das bag das kilo atta",
        {
            "customer": {"query": "Verma"},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 10, "unit": "bag"}],
        },
    )
    assert result.ok
    assert session.engine.draft is not None and session.engine.draft.customer_id == "C-004"
    assert [ln.sku_id for ln in session.engine.draft.lines] == [ATTA]
    assert session.doc("approvals", "AP-0007")["status"] == "pending"
    assert session.doc("orders", "A-1042")["status"] == "pending_approval"
    assert session.reserved(ATTA) == 25
    approve(session)
    assert session.doc("orders", "A-1042")["status"] == "confirmed"
    assert session.engine.draft is not None and session.engine.draft.customer_id == "C-004"
    assert session.doc("customers", "C-004")["outstanding"] == 0


def test_a_rejection_releases_the_stock_whether_or_not_the_session_is_open(
    session: Session,
) -> None:
    session.golden()
    session.ask_owner()
    session.engine.close()
    code = approvals.resolve_approval(
        "AP-0007", "reject", via="whatsapp", client=session.client, now=session.now
    )
    assert code == "OK"
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0 and session.doc("skus", ATTA)["stock"] == 200


def test_the_owner_has_two_hours(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert approvals.TIMEOUT == timedelta(hours=2)
    assert approve(session) == "OK"


def test_a_tap_after_two_hours_is_expired(session: Session) -> None:
    session.golden()
    session.ask_owner()
    late = session.now + timedelta(hours=2, minutes=1)
    code = approvals.resolve_approval(
        "AP-0007", "approve", via="whatsapp", client=session.client, now=late
    )
    assert code == "EXPIRED"
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0


def test_an_approval_that_cannot_be_booked_stays_held_and_says_so(session: Session) -> None:
    session.golden()
    session.ask_owner()
    session.client.collection("customers").document("C-001").update({"status": "on_hold"})
    assert approve(session) == "OK"
    event = session.events[-1]
    assert event["status"] == "approved" and event["order_status"] == "pending_approval"
    assert session.doc("orders", "A-1042")["status"] == "pending_approval"
    assert session.reserved(ATTA) == 25 and session.doc("skus", ATTA)["stock"] == 200


def test_a_second_tap_books_an_order_the_first_tap_could_not(session: Session) -> None:
    session.golden()
    session.ask_owner()
    session.client.collection("customers").document("C-001").update({"status": "on_hold"})
    assert approve(session) == "OK"
    assert session.doc("orders", "A-1042")["status"] == "pending_approval"
    session.client.collection("customers").document("C-001").update({"status": "active"})
    session.events.clear()
    assert approve(session) == "OK"
    assert session.doc("orders", "A-1042")["status"] == "confirmed"
    assert session.events[-1]["order_status"] == "confirmed"
    assert session.doc("skus", ATTA)["stock"] == 175
    assert approve(session) == "ALREADY_RESOLVED"
    assert session.doc("skus", ATTA)["stock"] == 175


def test_a_booking_error_does_not_lose_the_owners_answer(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.golden()
    session.ask_owner()

    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Firestore is down")

    monkeypatch.setattr(approvals, "commit_approved", explode)
    assert approve(session) == "OK"
    assert session.doc("approvals", "AP-0007")["status"] == "approved"
    assert session.events[-1]["order_status"] == "pending_approval"


def test_an_approved_order_that_never_booked_is_released_without_rewriting_the_approval(
    session: Session,
) -> None:
    session.golden()
    session.ask_owner()
    session.client.collection("customers").document("C-001").update({"status": "on_hold"})
    approve(session)
    late = session.now + timedelta(hours=2, minutes=1)
    assert approvals.expire_approval("AP-0007", client=session.client, now=late) == "OK"
    approval = session.doc("approvals", "AP-0007")
    assert approval["status"] == "approved" and approval["resolved_via"] == "whatsapp"
    assert approval["released_at"] is not None
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0
    assert session.events[-1]["status"] == "released"


# --- the language chosen on the rep screen -------------------------------------------------
def test_the_session_language_is_stored_and_used_for_the_owner_message(session: Session) -> None:
    session.engine.language = "hi"
    session.golden()
    session.ask_owner()
    assert session.doc("approvals", "AP-0007")["language"] == "hi"
    text = session.notify.call_args.args[1]
    assert "अनुमति AP-0007" in text and "12,900" in text and "46,500" in text


def test_the_default_language_is_english(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert session.doc("approvals", "AP-0007")["language"] == "en"
    assert session.notify.call_args.args[1].startswith("*Approval AP-0007 · Order A-1042*")


# --- what is sent after the owner decides ---------------------------------------------------
@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    send = AsyncMock(return_value="wamid.out")
    monkeypatch.setattr(wa_followup.whatsapp, "send_text", send)
    monkeypatch.setenv("OWNER_WHATSAPP", "+1 555-010-0123")
    monkeypatch.setenv("RETAILER_WHATSAPP", "+1 555-010-0456")
    return send


async def test_after_an_approval_the_owner_and_the_retailer_are_told(
    session: Session, sent: AsyncMock
) -> None:
    session.engine.language = "hinglish"
    session.golden()
    session.ask_owner()
    approve(session)
    await wa_followup.announce("AP-0007", client=session.client)
    recipients = {call.args[0]: call.args[1] for call in sent.await_args_list}
    assert set(recipients) == {"+1 555-010-0123", "+1 555-010-0456"}
    assert "approve ho gaya" in recipients["+1 555-010-0123"]
    assert "A-1042" in recipients["+1 555-010-0123"]
    retailer = recipients["+1 555-010-0456"]
    assert "Order confirm ho gaya" in retailer and "12,900" in retailer
    assert "AP-0007" not in retailer and "46,500" not in retailer


async def test_after_a_rejection_only_the_owner_is_told(session: Session, sent: AsyncMock) -> None:
    session.golden()
    session.ask_owner()
    approvals.resolve_approval(
        "AP-0007", "reject", via="whatsapp", client=session.client, now=session.now
    )
    await wa_followup.announce("AP-0007", client=session.client)
    assert [call.args[0] for call in sent.await_args_list] == ["+1 555-010-0123"]
    assert "rejected" in sent.await_args_list[0].args[1]


async def test_a_failed_send_never_blocks_the_order(session: Session, sent: AsyncMock) -> None:
    session.golden()
    session.ask_owner()
    approve(session)
    sent.side_effect = RuntimeError("Meta is down")
    await wa_followup.announce("AP-0007", client=session.client)
    assert session.doc("orders", "A-1042")["status"] == "confirmed"


async def test_without_a_retailer_number_nothing_is_sent_to_the_retailer(
    session: Session, sent: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RETAILER_WHATSAPP")
    session.golden()
    session.ask_owner()
    approve(session)
    await wa_followup.announce("AP-0007", client=session.client)
    assert [call.args[0] for call in sent.await_args_list] == ["+1 555-010-0123"]


async def test_a_released_order_is_reported_to_the_owner_as_released(
    session: Session, sent: AsyncMock
) -> None:
    session.golden()
    session.ask_owner()
    session.client.collection("customers").document("C-001").update({"status": "on_hold"})
    approve(session)
    late = session.now + timedelta(hours=2, minutes=1)
    approvals.expire_approval("AP-0007", client=session.client, now=late)
    await wa_followup.announce("AP-0007", client=session.client)
    text = sent.await_args_list[0].args[1]
    assert "released" in text and "expired" not in text


async def test_the_retailer_message_goes_only_for_the_demo_retailer(
    session: Session, sent: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RETAILER_CUSTOMER_ID", "C-004")
    session.golden()
    session.ask_owner()
    approve(session)
    await wa_followup.announce("AP-0007", client=session.client)
    assert [call.args[0] for call in sent.await_args_list] == ["+1 555-010-0123"]


async def test_each_message_is_traced_without_a_phone_number(
    session: Session, sent: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    traced: list[tuple] = []
    monkeypatch.setattr(wa_followup, "emit", lambda *args: traced.append(args) or "id")
    session.golden()
    session.ask_owner()
    approve(session)
    await wa_followup.announce("AP-0007", client=session.client)
    assert [(t[1], t[3], t[4]) for t in traced] == [
        ("notify", "wa_owner_receipt", "ok"),
        ("notify", "wa_retailer", "ok"),
    ]
    assert "555" not in str(traced)


async def test_a_refused_send_logs_the_safe_reason_not_the_number(
    session: Session, sent: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    session.golden()
    session.ask_owner()
    approve(session)
    sent.side_effect = wa_followup.whatsapp.WhatsAppError("Meta HTTP 400 {'code': 131030}")
    with caplog.at_level("WARNING"):
        await wa_followup.announce("AP-0007", client=session.client)
    assert "Meta HTTP 400 {'code': 131030}" in caplog.text
    assert "555" not in caplog.text


async def test_undoing_a_booked_order_tells_the_owner_and_the_retailer(
    session: Session, sent: AsyncMock
) -> None:
    session.engine.language = "hinglish"
    session.golden()
    session.ask_owner()
    approve(session)
    assert session.engine.undo_order({"order_id": "A-1042"}).ok
    await wa_followup.announce_undo("A-1042", client=session.client)
    recipients = {call.args[0]: call.args[1] for call in sent.await_args_list}
    assert set(recipients) == {"+1 555-010-0123", "+1 555-010-0456"}
    assert "AP-0007" in recipients["+1 555-010-0123"] and "undo" in recipients["+1 555-010-0123"]
    assert "A-1042" in recipients["+1 555-010-0456"] and "AP-" not in recipients["+1 555-010-0456"]


async def test_undo_says_nothing_about_an_order_that_never_went_through_an_approval(
    session: Session, sent: AsyncMock
) -> None:
    update = session.says(
        "Sharma ji 5 bag das kilo atta",
        {
            "customer": {"query": "Sharma ji"},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5, "unit": "bag"}],
        },
    )
    assert update.ok, update
    assert session.engine.readback().ok
    session.now += timedelta(seconds=1)
    session.engine.record_user_turn("haan")
    confirmed = session.engine.confirm_order({"rep_confirmed": True})
    assert confirmed.ok
    session.engine.undo_order({"order_id": confirmed.data.order_id})
    await wa_followup.announce_undo(confirmed.data.order_id, client=session.client)
    sent.assert_not_awaited()


async def test_an_order_that_is_not_undone_sends_nothing(session: Session, sent: AsyncMock) -> None:
    session.golden()
    session.ask_owner()
    approve(session)
    await wa_followup.announce_undo("A-1042", client=session.client)
    sent.assert_not_awaited()
