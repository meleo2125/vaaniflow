"""Owner approval for T2 orders (U-31..U-40): request, resolve, supersede, expire, commit."""

import socket
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from unittest.mock import Mock
from uuid import uuid4

import pytest
from firebase_admin.firestore import Client

from app.connectors.firestore import FirestoreConnector
from app.engine import approvals
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.seed import commit_seed
from app.packs import load_pack

ATTA = "SKU-ATTA-10"
PARLE = "SKU-PARLEG-12"
GOLDEN = "Sharma ji pachchis bag das kilo atta aur das case Parle-G"
GOLDEN_PATCH = {
    "customer": {"query": "Sharma ji"},
    "items": [
        {"sku": {"query": "10 kilo atta"}, "qty": 25, "unit": "bag"},
        {"sku": {"query": "Parle-G"}, "qty": 10, "unit": "case"},
    ],
}
REASON = {"reason_code": "CREDIT_LIMIT_EXCEEDED"}


class Session:
    def __init__(self, client: Client, project: str) -> None:
        self.client = client
        self.now = datetime.now(UTC)
        self.notify = Mock(return_value="wamid.synthetic")
        self.events: list[dict] = []
        self.turns = count(1)
        self.erp = FirestoreConnector(project, client=client)
        self.engine = OrderEngine(
            self.erp,
            load_pack("distributor_orders"),
            session_id="approval-session",
            draft_id="DR-0001",
            route=4,
            clock=lambda: self.now,
            firestore=client,
            rep_id="R-01",
            emit_trace=Mock(),
            notify_owner=self.notify,
            on_approval=self.events.append,
        )

    def says(self, text: str, patch: dict | None = None):
        self.now += timedelta(seconds=1)
        evidence = SpeechEvidence(transcript=text, turn_id=f"t{next(self.turns)}", typed=True)
        self.engine.record_user_turn("")
        return self.engine.update_order(patch or {}, evidence=evidence)

    def golden(self):
        result = self.says(GOLDEN, GOLDEN_PATCH)
        assert result.data.requires_approval is True and result.data.speak is None
        return result

    def ask_owner(self, text: str = "haan, maang lo"):
        self.now += timedelta(seconds=1)
        self.engine.record_user_turn("")
        evidence = SpeechEvidence(transcript=text, turn_id=f"t{next(self.turns)}", typed=True)
        return self.engine.request_approval(REASON, evidence=evidence)

    def doc(self, collection: str, doc_id: str) -> dict | None:
        return self.client.collection(collection).document(doc_id).get().to_dict()

    def reserved(self, sku: str) -> int:
        return self.doc("skus", sku)["reserved"]


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = f"demo-wp41-{uuid4().hex[:12]}"
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    commit_seed(project)
    client = Client(project=project)
    try:
        yield Session(client, project)
    finally:
        client.close()


def approve(session: Session, approval_id: str = "AP-0007", **kwargs) -> str:
    return approvals.resolve_approval(
        approval_id, "approve", via="whatsapp", client=session.client, now=session.now, **kwargs
    )


def test_u31_request_creates_pending_approval_reserves_stock_and_asks_the_owner(
    session: Session,
) -> None:
    session.golden()
    result = session.ask_owner()
    assert result.ok and result.data.approval_id == "AP-0007"
    assert result.data.status == "pending" and result.data.sent_via == "whatsapp"
    approval = session.doc("approvals", "AP-0007")
    assert approval["status"] == "pending" and approval["order_id"] == "A-1042"
    assert approval["reason_code"] == "CREDIT_LIMIT_EXCEEDED" and approval["draft_version"] == 1
    assert approval["sent_via"] == "whatsapp" and approval["wa_message_id"] == "wamid.synthetic"
    order = session.doc("orders", "A-1042")
    assert order["status"] == "pending_approval" and order["total"] == 12900
    assert session.reserved(ATTA) == 25 and session.reserved(PARLE) == 10
    assert session.doc("skus", ATTA)["stock"] == 200
    session.notify.assert_called_once()
    approval_id, text = session.notify.call_args.args
    assert approval_id == "AP-0007"
    assert "Sharma General Store" in text and "12,900" in text and "46,500" in text
    assert "credit limit exceeded" in text


def test_asking_twice_asks_the_owner_once(session: Session) -> None:
    session.golden()
    session.ask_owner()
    again = session.ask_owner()
    assert not again.ok  # the order is the owner's now: there is no draft left to ask about
    assert session.reserved(ATTA) == 25
    session.notify.assert_called_once()


def test_u32_t1_draft_cannot_request_approval(session: Session) -> None:
    session.says(
        "Sharma ji paanch bag das kilo atta",
        {
            "customer": {"query": "Sharma ji"},
            "items": [{"sku": {"query": "10 kilo atta"}, "qty": 5}],
        },
    )
    result = session.ask_owner()
    assert not result.ok and result.code == "INVALID_STATE"
    session.notify.assert_not_called()


@pytest.mark.parametrize("reply", ["nahi", "kya", "haan nahi", "kyun?"])
def test_the_rep_must_agree_before_the_owner_is_asked(session: Session, reply: str) -> None:
    session.golden()
    result = session.ask_owner(reply)
    assert not result.ok and result.code == "NO_USER_CONFIRMATION"
    session.notify.assert_not_called()
    assert session.doc("approvals", "AP-0007") is None


def test_the_reason_must_match_a_validation_issue(session: Session) -> None:
    session.golden()
    session.now += timedelta(seconds=1)
    session.engine.record_user_turn("")
    result = session.engine.request_approval(
        {"reason_code": "ORDER_VALUE_HIGH"},
        evidence=SpeechEvidence(transcript="haan", turn_id="x", typed=True),
    )
    assert not result.ok and result.code == "INVALID_STATE"


def test_a_failed_whatsapp_send_leaves_the_approval_pending_in_the_erp(session: Session) -> None:
    session.notify.side_effect = RuntimeError("down")
    session.golden()
    result = session.ask_owner()
    assert result.ok and result.data.sent_via == "erp" and result.data.status == "pending"
    assert session.doc("approvals", "AP-0007")["sent_via"] == "erp"


def test_u35_confirm_and_readback_wait_for_the_owner(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert session.engine.readback().code != "OK"
    session.engine.record_user_turn("haan")
    assert session.engine.confirm_order({"rep_confirmed": True}).code != "OK"
    assert session.doc("orders", "A-1042")["status"] == "pending_approval"


def test_u34_reject_releases_the_reservation_and_blocks_the_order(session: Session) -> None:
    session.golden()
    session.ask_owner()
    code = approvals.resolve_approval(
        "AP-0007", "reject", via="whatsapp", client=session.client, now=session.now
    )
    assert code == "OK" and session.events[-1]["status"] == "rejected"
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0 and session.reserved(PARLE) == 0
    assert session.doc("skus", ATTA)["stock"] == 200
    session.engine.record_user_turn("haan")
    assert not session.engine.confirm_order({"rep_confirmed": True}).ok
    assert session.doc("orders", "A-1042")["status"] == "rejected"


def test_u40_a_second_tap_resolves_once_only(session: Session) -> None:
    session.golden()
    session.ask_owner()
    assert approve(session) == "OK"
    assert approve(session) == "ALREADY_RESOLVED"
    reject = approvals.resolve_approval(
        "AP-0007", "reject", via="whatsapp", client=session.client, now=session.now
    )
    assert reject == "ALREADY_RESOLVED"
    assert session.doc("approvals", "AP-0007")["status"] == "approved"
    assert len(session.events) == 1


def test_unknown_approval_changes_nothing(session: Session) -> None:
    assert approve(session, "AP-9999") == "NOT_FOUND"


def test_u38_timeout_expires_the_approval_and_a_late_tap_changes_nothing(
    session: Session,
) -> None:
    session.golden()
    session.ask_owner()
    late = session.now + timedelta(hours=2, minutes=1)
    assert approvals.expire_approval("AP-0007", client=session.client, now=late) == "OK"
    assert session.events[-1]["status"] == "expired"
    assert session.doc("approvals", "AP-0007")["resolved_via"] == "timeout"
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0
    assert approve(session) == "ALREADY_RESOLVED"


def test_a_tap_after_the_timeout_is_treated_as_expired(session: Session) -> None:
    session.golden()
    session.ask_owner()
    late = session.now + timedelta(hours=2, minutes=1)
    code = approvals.resolve_approval(
        "AP-0007", "approve", via="whatsapp", client=session.client, now=late
    )
    assert code == "EXPIRED"
    assert session.doc("approvals", "AP-0007")["status"] == "rejected"
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved(ATTA) == 0


# Review findings
def test_a_yes_in_the_same_turn_as_the_offer_does_not_ask_the_owner(session: Session) -> None:
    session.now += timedelta(seconds=1)
    evidence = SpeechEvidence(transcript=GOLDEN + " haan", turn_id="same", typed=True)
    session.engine.record_user_turn("")
    result = session.engine.update_order(GOLDEN_PATCH, evidence=evidence)
    assert result.data.requires_approval is True
    asked = session.engine.request_approval(REASON, evidence=evidence)
    assert not asked.ok and asked.code == "NO_USER_CONFIRMATION"
    session.notify.assert_not_called()


def test_a_yes_to_a_later_unrelated_question_does_not_ask_the_owner(session: Session) -> None:
    session.golden()
    session.engine.record_user_turn("")  # an unrelated turn passes without update_order
    asked = session.ask_owner("haan")
    assert not asked.ok and asked.code == "NO_USER_CONFIRMATION"
    session.notify.assert_not_called()


def test_the_offer_is_used_up_by_one_request(session: Session) -> None:
    session.golden()
    assert session.ask_owner().ok
    assert session.engine.approval_offer is None


@pytest.mark.parametrize(
    "reply", ["ok, but reduce it", "haan 500 bag chahiye", "haan lekin kam karo"]
)
def test_consent_must_be_the_whole_reply(session: Session, reply: str) -> None:
    session.golden()
    assert session.ask_owner(reply).code == "NO_USER_CONFIRMATION"


def test_withdrawing_after_the_order_is_confirmed_changes_nothing(session: Session) -> None:
    session.golden()
    session.ask_owner()
    approve(session)
    late = session.now + timedelta(hours=2, minutes=1)
    approvals.expire_approval("AP-0007", client=session.client, now=late)
    assert session.doc("orders", "A-1042")["status"] == "confirmed"
    assert session.doc("skus", ATTA)["stock"] == 175 and session.reserved(ATTA) == 0


def test_resolution_is_traced(session: Session) -> None:
    session.golden()
    session.ask_owner()
    traced = []
    from app.engine import approvals as module

    module.trace_sink = lambda *args: traced.append(args)
    try:
        approve(session)
    finally:
        module.trace_sink = None
    assert traced and traced[0][1:4] == ("human_gate", "human", "approval_resolved")
    assert traced[0][0] == "approval-session" and traced[0][6]["status"] == "approved"
