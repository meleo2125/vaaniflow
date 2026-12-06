import socket
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from firebase_admin.firestore import Client

from app.connectors.firestore import FirestoreConnector
from app.engine.commit import idempotency_key
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.seed import commit_seed, load_seed_documents
from app.packs import load_pack

ATTA = "SKU-ATTA-10"
NOODLES = "SKU-MAGGI-12"


class Scenario:
    def __init__(self, client: Client, project: str) -> None:
        self.client = client
        self.erp = FirestoreConnector(project)
        self.now = datetime.now(UTC)
        self.events: list[tuple[str, str]] = []
        self.engine = self.new_session("first-session")

    def new_session(self, session_id: str) -> OrderEngine:
        return OrderEngine(
            self.erp,
            load_pack("distributor_orders"),
            session_id=session_id,
            draft_id="DR-0001",
            route=4,
            clock=lambda: self.now,
            firestore=self.client,
            rep_id="R-01",
            on_order_change=lambda order_id, status: self.events.append((order_id, status)),
        )

    def draft(
        self,
        *,
        engine: OrderEngine | None = None,
        customer: str = "C-001",
        sku: str = ATTA,
        qty: int = 5,
        transcript: str = "Sharma ji 5 bag atta",
    ) -> None:
        engine = engine or self.engine
        result = engine.upsert_draft(
            {"customer_id": customer, "lines": [{"sku_id": sku, "qty": qty}]},
            evidence=SpeechEvidence(transcript, 15, "proposal", quantities={sku: qty}),
        )
        assert result.ok
        validated = engine.validate_draft()
        assert validated.ok and validated.data.tier == "T1"
        assert not validated.data.low_confidence_slots

    def confirmable(self, engine: OrderEngine | None = None) -> None:
        engine = engine or self.engine
        readback = engine.readback()
        assert readback.ok and readback.data.version == 1
        self.now += timedelta(seconds=1)
        engine.record_user_turn("haan")

    def records(self, collection: str) -> dict[str, dict]:
        return {doc.id: doc.to_dict() for doc in self.client.collection(collection).stream()}

    def assert_no_writes(self) -> None:
        assert len(self.records("orders")) == 13
        for collection in ("ledger", "stock_movements", "idempotency", "counters"):
            assert self.records(collection) == {}
        assert self.events == []


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[Scenario]:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")

    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = f"demo-wp22-{uuid4().hex[:12]}"
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    from app.engine import seed

    now = datetime.now(UTC)
    documents = load_seed_documents(now)
    documents["orders"]["A-1000"]["status"] = "delivered"
    dispatched = getattr(request, "param", None)
    if dispatched is not None:
        order_id = "A-1001"
        order = documents["orders"][order_id]
        if dispatched:
            order["dispatched_at"] = now
        customer_id = order["customer_id"]
        documents["customers"][customer_id]["outstanding"] += order["total"]
        for line in order["lines"]:
            documents["skus"][line["sku_id"]]["stock"] -= line["qty"]
        documents["ledger"] = {
            f"{order_id}-debit": {
                "customer_id": customer_id,
                "order_id": order_id,
                "type": "debit",
                "amount": order["total"],
                "reason": "order",
                "created_at": order["created_at"],
            },
        }
    with monkeypatch.context() as patch:
        patch.setattr(seed, "load_seed_documents", lambda now: documents)
        commit_seed(project)
    client = Client(project=project)
    try:
        yield Scenario(client, project)
    finally:
        client.close()


@pytest.mark.parametrize(
    ("scenario", "dispatched"),
    [(True, True), (False, False)],
    indirect=["scenario"],
    ids=["dispatched", "not-dispatched"],
)
def test_undo_dispatch_timestamp(scenario: Scenario, dispatched: bool) -> None:
    order_id = "A-1001"
    before = {
        name: scenario.records(name)
        for name in ("orders", "customers", "skus", "ledger", "stock_movements")
    }
    order = before["orders"][order_id]
    assert order["status"] == "confirmed"
    assert ("dispatched_at" in order) == dispatched
    result = scenario.engine.undo_order({"order_id": order_id})
    if dispatched:
        assert not result.ok and result.code == "UNDO_NOT_ALLOWED"
        assert result.message == "This order has already been dispatched."
        assert {name: scenario.records(name) for name in before} == before
        assert scenario.events == []
    else:
        assert result.ok and result.data.status == "undone"
        assert scenario.records("orders")[order_id]["status"] == "undone"
        assert scenario.records("ledger")[f"{order_id}-reversal"]["reverses"] == f"{order_id}-debit"
        assert scenario.records("customers")[order["customer_id"]]["outstanding"] == 33_600
        assert scenario.events == [(order_id, "undone")]


def test_u21_rejects_confirmation_without_readback(scenario: Scenario) -> None:
    scenario.draft()
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert not result.ok and result.code == "READBACK_REQUIRED"
    assert result.data.next == "Call readback first"
    scenario.assert_no_writes()


def test_u22_rejects_false_rep_confirmation(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    result = scenario.engine.confirm_order({"rep_confirmed": False})
    assert not result.ok and result.code == "NO_USER_CONFIRMATION"
    scenario.assert_no_writes()


def test_u23_requires_nonempty_later_final_turn(scenario: Scenario) -> None:
    scenario.draft()
    assert scenario.engine.readback().ok
    scenario.engine.record_user_turn("haan")  # Same instant as read-back.
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert not result.ok and result.code == "NO_USER_CONFIRMATION"
    scenario.now += timedelta(seconds=1)
    scenario.engine.record_user_turn("   ")
    assert scenario.engine.confirm_order({"rep_confirmed": True}).code == "NO_USER_CONFIRMATION"
    scenario.assert_no_writes()


def test_u24_edit_invalidates_readback(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    edited = scenario.engine.edit_draft_line({"sku_id": ATTA, "qty": 6})
    assert edited.ok and edited.data.version == 2
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert not result.ok and result.code == "READBACK_REQUIRED"
    scenario.assert_no_writes()


def test_u25_commits_t1_and_rereads_order(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert result.ok and result.data.order_id == "A-1042" and result.data.total == 2100
    order = scenario.erp.get_order(result.data.order_id)
    assert order is not None and order["status"] == "confirmed" and order["total"] == 2100
    assert order["rep_id"] == "R-01" and order["readback_version"] == 1
    assert scenario.records("customers")["C-001"]["outstanding"] == 35_700
    assert scenario.records("skus")[ATTA]["stock"] == 195
    debit = next(iter(scenario.records("ledger").values()))
    assert (debit["type"], debit["amount"], debit["order_id"]) == ("debit", 2100, "A-1042")
    movement = next(iter(scenario.records("stock_movements").values()))
    assert (movement["delta"], movement["sku_id"], movement["reason"]) == (-5, ATTA, "order")
    assert scenario.events == [("A-1042", "confirmed")]


def test_u26_replay_writes_once(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = sorted(
            pool.map(scenario.engine.confirm_order, [{"rep_confirmed": True}] * 2),
            key=lambda result: result.code == "IDEMPOTENT_REPLAY",
        )
    assert first.ok and first.code == "OK" and replay.ok and replay.code == "IDEMPOTENT_REPLAY"
    assert replay.data == first.data
    assert len(scenario.records("orders")) == 14
    assert len(scenario.records("ledger")) == len(scenario.records("stock_movements")) == 1
    key = idempotency_key("first-session", "DR-0001", 1)
    assert scenario.records("idempotency")[key]["order_id"] == first.data.order_id
    assert scenario.events == [("A-1042", "confirmed")]


def test_u27_rechecks_stock_without_partial_writes(scenario: Scenario) -> None:
    scenario.draft(sku=NOODLES, transcript="Sharma ji 5 case noodles")
    scenario.confirmable()
    other = scenario.new_session("other-session")
    scenario.draft(
        engine=other,
        customer="C-004",
        sku=NOODLES,
        qty=4,
        transcript="Verma ji 4 case noodles",
    )
    scenario.confirmable(other)
    assert other.confirm_order({"rep_confirmed": True}).ok
    before = {
        name: scenario.records(name)
        for name in (
            "customers",
            "skus",
            "orders",
            "ledger",
            "stock_movements",
            "idempotency",
            "counters",
        )
    }
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert not result.ok and result.code == "OUT_OF_STOCK"
    assert {name: scenario.records(name) for name in before} == before
    assert scenario.events == [("A-1042", "confirmed")]


def test_u28_undo_posts_linked_reversals(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    assert scenario.engine.confirm_order({"rep_confirmed": True}).ok
    assert scenario.engine.claims.status == "placed"
    result = scenario.engine.undo_order({})
    assert scenario.engine.claims.status == "cancelled"
    assert result.ok and result.data.order_id == "A-1042" and result.data.status == "undone"
    assert scenario.records("orders")["A-1042"]["status"] == "undone"
    ledger = scenario.records("ledger")
    debit_id = next(ref for ref, entry in ledger.items() if entry["type"] == "debit")
    reversal = next(entry for entry in ledger.values() if entry["type"] == "reversal")
    assert reversal["amount"] == 2100 and reversal["reverses"] == debit_id
    assert scenario.records("customers")["C-001"]["outstanding"] == 33_600
    assert scenario.records("skus")[ATTA]["stock"] == 200
    assert sorted(row["delta"] for row in scenario.records("stock_movements").values()) == [-5, 5]
    assert scenario.events == [("A-1042", "confirmed"), ("A-1042", "undone")]


def test_u29_rejects_second_undo(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    assert scenario.engine.confirm_order({"rep_confirmed": True}).ok
    assert scenario.engine.undo_order({}).ok
    result = scenario.engine.undo_order({"order_id": "A-1042"})
    assert not result.ok and result.code == "UNDO_NOT_ALLOWED"
    replay = scenario.engine.confirm_order({"rep_confirmed": True})
    assert replay.ok and replay.code == "IDEMPOTENT_REPLAY"
    assert scenario.engine.claims.status == "cancelled"  # a replay does not make it placed again
    assert replay.data.order_id == "A-1042" and replay.data.status == "undone"
    assert replay.data.total == 2100
    assert replay.data.next == "Report the current order status and do not claim a new order."
    assert len(scenario.records("ledger")) == len(scenario.records("stock_movements")) == 2
    assert len(scenario.events) == 2


def test_u30_rejects_undo_after_delivery(scenario: Scenario) -> None:
    result = scenario.engine.undo_order({"order_id": "A-1000"})
    assert not result.ok and result.code == "UNDO_NOT_ALLOWED"
    assert scenario.records("orders")["A-1000"]["status"] == "delivered"
    scenario.assert_no_writes()


def test_client_undo_is_scoped_to_its_own_session(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    assert scenario.engine.confirm_order({"rep_confirmed": True}).ok
    before = {
        name: scenario.records(name)
        for name in ("orders", "customers", "skus", "ledger", "stock_movements")
    }
    other = scenario.new_session("second-session")
    # Another session's order and a seeded history order must look like they do not exist.
    for order_id in ("A-1042", "A-1001"):
        result = other.undo_order({"order_id": order_id}, own_session_only=True)
        assert not result.ok and result.code == "NOT_FOUND"
    assert {name: scenario.records(name) for name in before} == before

    result = scenario.engine.undo_order({"order_id": "A-1042"}, own_session_only=True)
    assert result.ok and result.data.order_id == "A-1042" and result.data.status == "undone"


def test_a_failing_trace_write_cannot_fail_a_booked_order(scenario: Scenario) -> None:
    def broken(*args: object) -> str:
        raise RuntimeError("trace store unavailable")

    engine = OrderEngine(
        scenario.erp,
        load_pack("distributor_orders"),
        session_id="trace-down",
        draft_id="DR-0001",
        route=4,
        clock=lambda: scenario.now,
        firestore=scenario.client,
        rep_id="R-01",
        emit_trace=broken,
    )
    scenario.draft(engine=engine)
    scenario.confirmable(engine)
    result = engine.confirm_order({"rep_confirmed": True})
    assert result.ok and result.code == "OK" and result.data.order_id == "A-1042"
    assert scenario.records("orders")["A-1042"]["status"] == "confirmed"


def test_a_confirmed_order_tells_the_model_how_to_undo_it(scenario: Scenario) -> None:
    scenario.draft()
    scenario.confirmable()
    result = scenario.engine.confirm_order({"rep_confirmed": True})
    assert result.ok and result.data.next is not None
    assert "undo_order" in result.data.next and "A-1042" not in result.data.next


def test_a_retry_after_an_error_that_hit_after_the_commit_counts_as_placed(
    scenario: Scenario,
) -> None:
    """D-100: the commit landed but the answer was lost; the retry must back "order placed"."""
    scenario.draft()
    scenario.confirmable()
    assert scenario.engine.confirm_order({"rep_confirmed": True}).ok
    scenario.engine.claims.status = None  # the first call raised before its result was recorded
    replay = scenario.engine.confirm_order({"rep_confirmed": True})
    assert replay.ok and replay.code == "IDEMPOTENT_REPLAY"
    assert scenario.engine.claims.status == "placed"
    assert len(scenario.records("orders")) == 14  # still one new order
