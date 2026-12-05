"""Golden path through the typed gateway: T2 order, owner taps Approve, read-back, confirm."""

import time
from unittest.mock import AsyncMock

import pytest

from app.connectors import whatsapp
from app.connectors.firestore import FirestoreConnector
from app.engine import approvals
from tests.test_approvals import GOLDEN, GOLDEN_PATCH, REASON
from tests.test_slate_gateway import SCRIPT, session, shown  # noqa: F401
from tests.test_text_gateway import typed_session  # noqa: F401

SCRIPT[GOLDEN] = [[("update_order", GOLDEN_PATCH)]]
SCRIPT["haan, maang lo"] = [[("request_approval", REASON)]]
SCRIPT["haan maang lo"] = SCRIPT["haan, maang lo"]


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    send = AsyncMock(return_value="wamid.synthetic")
    monkeypatch.setattr(whatsapp, "send_approval_buttons", send)
    monkeypatch.setenv("OWNER_WHATSAPP", "+1 555-010-0123")
    monkeypatch.setattr(approvals, "_client", None)
    return send


def wait_for(ws, predicate, tries: int = 20) -> list[dict]:
    events = []
    for _ in range(tries):
        event = ws.receive_json()
        events.append(event)
        if predicate(event):
            return events
    raise AssertionError(f"event never arrived: {events}")


def test_golden_path_books_the_order_when_the_owner_taps_approve(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    offer = shown(turn(GOLDEN))
    assert "Owner se approval maangu?" in offer and "46,500" in offer
    assert "Confirm karun?" not in offer
    assert FirestoreConnector(project).get_order("A-1042") is None
    owner.assert_not_awaited()

    asked = shown(turn("haan, maang lo"))
    assert "AP-0007" in asked
    owner.assert_awaited_once()
    assert owner.await_args.args[1] == "AP-0007" and "12,900" in owner.await_args.args[2]
    order = FirestoreConnector(project).get_order("A-1042")
    assert order is not None and order["status"] == "pending_approval"

    # The rep says yes before the owner answers: nothing may commit.
    turn("haan")
    assert FirestoreConnector(project).get_order("A-1042")["status"] == "pending_approval"

    # The owner taps Approve on WhatsApp: the webhook resolves the approval.
    assert approvals.resolve_approval("AP-0007", "approve", via="whatsapp") == "OK"
    # No read-back and no second yes: the owner's tap is the gate, and the engine books the order.
    events = wait_for(ws, lambda e: "Approval aa gaya" in e.get("text", ""))
    text = shown(events)
    assert "Order A-1042 confirmed" in text and "Rs 12,900" in text
    assert {"type": "order.update", "order_id": "A-1042", "status": "confirmed"} in events
    erp = FirestoreConnector(project)
    assert erp.get_order("A-1042")["status"] == "confirmed"
    assert (
        erp.get_sku("SKU-ATTA-10")["stock"] == 175 and erp.get_sku("SKU-PARLEG-12")["stock"] == 70
    )
    assert erp.get_customer("C-001")["outstanding"] == 46500
    ws.send_json({"type": "stop"})


def test_owner_reject_tells_the_rep_and_leaves_no_order(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    turn(GOLDEN)
    turn("haan, maang lo")
    assert approvals.resolve_approval("AP-0007", "reject", via="whatsapp") == "OK"
    events = wait_for(ws, lambda e: "reject" in e.get("text", "").lower())
    assert "nahi hua" in shown(events)
    turn("haan")
    erp = FirestoreConnector(project)
    assert erp.get_order("A-1042")["status"] == "rejected"
    assert (
        erp.get_sku("SKU-ATTA-10")["stock"] == 200 and erp.get_sku("SKU-ATTA-10")["reserved"] == 0
    )
    ws.send_json({"type": "stop"})


def test_model_cannot_ask_the_owner_without_the_rep_agreeing(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    turn(GOLDEN)
    SCRIPT["kya?"] = [[("request_approval", REASON)]]
    turn("kya?")
    assert live.responses["request_approval"][-1]["code"] == "NO_USER_CONFIRMATION"
    owner.assert_not_awaited()
    assert FirestoreConnector(project).get_order("A-1042") is None
    ws.send_json({"type": "stop"})
    time.sleep(0)


def test_events_carry_the_draft_and_the_approval_state(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    first = turn(GOLDEN)
    drafts = [event["draft"] for event in first if event["type"] == "draft.update"]
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft["customer"] == {"customer_id": "C-001", "name": "Sharma General Store"}
    assert [
        (ln["sku_id"], ln["qty"], ln["unit"], ln["price"], ln["line_total"])
        for ln in draft["lines"]
    ] == [
        ("SKU-ATTA-10", 25, "bag", 420, 10500),
        ("SKU-PARLEG-12", 10, "case", 240, 2400),
    ]
    assert draft["total"] == 12900 and draft["version"] == 1
    assert draft["credit"] == {"limit": 40000, "outstanding": 33600, "projected": 46500}
    assert [issue["code"] for issue in draft["issues"]] == ["CREDIT_LIMIT_EXCEEDED"]
    assert draft["readback_done"] is False

    asked = turn("haan, maang lo")
    assert {"type": "approval.update", "approval_id": "AP-0007", "status": "pending"} in asked

    assert approvals.resolve_approval("AP-0007", "approve", via="whatsapp") == "OK"
    events = wait_for(ws, lambda e: "Approval aa gaya" in e.get("text", ""))
    approved = {"type": "approval.update", "approval_id": "AP-0007", "status": "approved"}
    assert events.index(approved) < next(
        i for i, event in enumerate(events) if "Approval aa gaya" in event.get("text", "")
    )
    ws.send_json({"type": "stop"})


def test_a_rejected_approval_is_announced_to_the_client(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    turn(GOLDEN)
    turn("haan, maang lo")
    assert approvals.resolve_approval("AP-0007", "reject", via="erp") == "OK"
    events = wait_for(ws, lambda e: "nahi hua" in e.get("text", ""))
    assert {"type": "approval.update", "approval_id": "AP-0007", "status": "rejected"} in events
    ws.send_json({"type": "stop"})


def test_the_language_on_the_start_frame_reaches_the_owner_message(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    turn(GOLDEN)
    turn("haan, maang lo")
    text = owner.await_args.args[2]
    assert "अनुमति AP-0007" in text and "12,900" in text
    stored = approvals.get_approval(approvals._shared_client(), "AP-0007")
    assert stored is not None and stored["language"] == "hi"
    ws.send_json({"type": "stop"})


def test_the_rep_moves_on_and_the_late_answer_is_marked_earlier(session, owner) -> None:  # noqa: F811
    ws, live, project, turn = session
    turn(GOLDEN)
    turn("haan, maang lo")
    SCRIPT["Verma ji das bag atta"] = [
        [
            (
                "update_order",
                {
                    "customer": {"query": "Verma"},
                    "items": [{"sku": {"query": "10 kilo atta"}, "qty": 10, "unit": "bag"}],
                },
            )
        ]
    ]
    turn("Verma ji das bag atta")
    assert approvals.resolve_approval("AP-0007", "approve", via="whatsapp") == "OK"
    events = wait_for(ws, lambda e: "Approval aa gaya" in e.get("text", ""))
    update = {"type": "order.update", "order_id": "A-1042", "status": "confirmed", "earlier": True}
    assert update in events
    erp = FirestoreConnector(project)
    assert erp.get_order("A-1042")["status"] == "confirmed"
    ws.send_json({"type": "stop"})
