import socket
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.connectors.firestore import FirestoreConnector, Record
from app.engine.approvals import owner_approval_reason
from app.engine.confidence import SpeechEvidence
from app.engine.disambiguation import ResolutionContext
from app.engine.drafts import OrderEngine
from app.engine.seed import commit_seed, load_seed_documents
from app.packs import load_pack

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
ATTA = "SKU-ATTA-10"
PARLE = "SKU-PARLEG-12"


class FixtureErp:
    def __init__(self) -> None:
        self.documents = load_seed_documents(NOW)

    def get_customer(self, customer_id: str) -> Record | None:
        return self.documents["customers"].get(customer_id)

    def list_customers(self) -> list[Record]:
        return [
            {"customer_id": key, **record} for key, record in self.documents["customers"].items()
        ]

    def get_sku(self, sku_id: str) -> Record | None:
        return self.documents["skus"].get(sku_id)

    def list_skus(self) -> list[Record]:
        return [{"sku_id": key, **record} for key, record in self.documents["skus"].items()]

    def get_order(self, order_id: str) -> Record | None:
        return self.documents["orders"].get(order_id)

    def list_pending_approvals(self) -> list[Record]:
        return [
            {"approval_id": key, **row}
            for key, row in self.documents.get("approvals", {}).items()
            if row["status"] == "pending"
        ]

    def get_delivery(self, order_id: str) -> Record | None:
        return self.documents["deliveries"].get(order_id)

    def list_orders(self, limit: int) -> list[Record]:
        newest = sorted(
            ({**order, "order_id": key} for key, order in self.documents["orders"].items()),
            key=lambda order: order["created_at"],
            reverse=True,
        )
        return newest[:limit]

    def list_recent_orders(self, customer_id: str, since: datetime) -> list[Record]:
        return [
            {**order, "order_id": key}
            for key, order in self.documents["orders"].items()
            if order["customer_id"] == customer_id and order["created_at"] >= since
        ]


def discard_trace(*args: object) -> str:
    return "test-trace"


@pytest.fixture
def erp() -> FixtureErp:
    return FixtureErp()


@pytest.fixture
def engine(erp: FixtureErp) -> OrderEngine:
    return OrderEngine(
        erp,
        load_pack("distributor_orders"),
        session_id="test",
        draft_id="DR-0001",
        route=4,
        clock=lambda: NOW,
        emit_trace=discard_trace,
    )


def u01(engine: OrderEngine) -> None:
    result = engine.find_customer("Sharma ji")
    assert result.ok and result.data.matches[0].customer_id == "C-001"
    assert not result.data.needs_disambiguation
    assert result.data.next == "Proceed with the top match and name the choice in the read-back."


def u02(engine: OrderEngine) -> None:
    result = engine.find_customer("Sharma")
    assert result.ok and result.code == "AMBIGUOUS"
    assert [match.customer_id for match in result.data.matches[:2]] == ["C-001", "C-002"]
    assert result.data.needs_disambiguation


def u03(engine: OrderEngine) -> None:
    for query in ("शर्मा जी", "Shrma jee", "गुप्ता जी", "Gupta Provisiom"):
        result = engine.find_customer(query)
        assert result.ok
        assert result.data.matches[0].customer_id == (
            "C-003" if query.startswith(("गु", "Gupta")) else "C-001"
        )


def u04(engine: OrderEngine) -> None:
    for query in ("Murugan anna", "முருகன்"):
        result = engine.find_customer(query)
        assert result.ok and result.data.matches[0].customer_id == "C-006"


def u05(engine: OrderEngine) -> None:
    result = engine.find_customer("Zxqv")
    assert not result.ok and result.code == "NOT_FOUND"


def u06(engine: OrderEngine) -> None:
    for query in ("aata", "atta", "आटा"):
        result = engine.find_sku(query)
        assert result.ok
        assert result.data.matches[0].sku_id == ATTA
        assert {match.sku_id for match in result.data.matches[:3]} == {
            ATTA,
            "SKU-ATTA-5",
            "SKU-ATTA-20",
        }
        assert result.data.needs_disambiguation
    sized = engine.find_sku("5 kilo atta")
    assert sized.ok and sized.data.matches[0].sku_id == "SKU-ATTA-5"
    assert not sized.data.needs_disambiguation
    usual = engine.find_sku("SKU-ATTA-10", context=ResolutionContext(usual_quantities={ATTA: 18}))
    assert (
        usual.ok
        and usual.data.next is not None
        and "suggest the usual quantity of 18" in usual.data.next
    )
    assert engine.draft is None


def u07(engine: OrderEngine) -> None:
    result = engine.find_sku("parle ji")
    assert result.ok and result.data.matches[0].sku_id == PARLE
    assert not result.data.needs_disambiguation


def u08(engine: OrderEngine) -> None:
    result = engine.find_sku("tel")
    assert result.ok and result.data.matches[0].sku_id == "SKU-OIL-1"


def propose(
    engine: OrderEngine,
    customer: str,
    lines: list[tuple[str, int]],
    transcript: str = "",
    snr: float = 15,
    observed: dict[str, int] | None = None,
) -> None:
    result = engine.upsert_draft(
        {"customer_id": customer, "lines": [{"sku_id": sku, "qty": qty} for sku, qty in lines]},
        evidence=SpeechEvidence(
            transcript or None,
            snr,
            quantities=observed if observed is not None else (dict(lines) if transcript else {}),
        ),
    )
    assert result.ok


def golden_path(engine: OrderEngine) -> None:
    propose(
        engine, "C-001", [(ATTA, 20), (PARLE, 10)], "Sharma ji bees bag atta aur 10 case Parle-G"
    )
    changed = engine.edit_draft_line(
        {"sku_id": ATTA, "qty": 25},
        evidence=SpeechEvidence("nahi, atta pachchis bag", 15, quantities={ATTA: 25}),
    )
    assert changed.ok and changed.data.total == 12_900
    result = engine.validate_draft()
    assert result.ok
    assert result.data.totals.order_total == 12_900
    assert result.data.credit.model_dump() == {
        "limit": 40_000,
        "outstanding": 33_600,
        "projected": 46_500,
    }
    assert [(issue.code, issue.tier) for issue in result.data.issues] == [
        ("CREDIT_LIMIT_EXCEEDED", "T2")
    ]
    assert result.data.requires_approval and not result.data.blocked
    assert not result.data.low_confidence_slots


def u09(engine: OrderEngine) -> None:
    golden_path(engine)


def u10(engine: OrderEngine) -> None:
    propose(engine, "C-001", [(ATTA, 5)], "Sharma ji 5 bag atta")
    result = engine.validate_draft()
    assert result.ok and result.data.issues == []
    assert result.data.tier == "T1"


def u11(engine: OrderEngine) -> None:
    propose(engine, "C-005", [(ATTA, 1)])
    result = engine.validate_draft()
    assert result.ok and result.data.blocked and not result.data.requires_approval
    assert ("CUSTOMER_ON_HOLD", "T3") in [(i.code, i.tier) for i in result.data.issues]


def u12(engine: OrderEngine) -> None:
    propose(engine, "C-001", [("SKU-OLD-BISC", 1)])
    result = engine.validate_draft()
    assert result.ok and result.data.blocked
    issue = next(
        i for i in result.model_dump()["data"]["issues"] if i["code"] == "SKU_DISCONTINUED"
    )
    assert issue["tier"] == "T3" and issue["substitute_sku_id"] == PARLE


def u13(engine: OrderEngine) -> None:
    propose(engine, "C-001", [("SKU-MAGGI-12", 10)])
    result = engine.validate_draft()
    assert result.ok and result.data.blocked
    issue = next(i for i in result.data.issues if i.code == "OUT_OF_STOCK")
    assert issue.tier == "T3" and issue.sku_id == "SKU-MAGGI-12"


def u14(engine: OrderEngine, erp: FixtureErp) -> None:
    erp.documents["skus"]["SKU-OIL-1"]["price"] = 550
    erp.documents["skus"]["SKU-OIL-1"]["stock"] = 100
    propose(engine, "C-007", [("SKU-OIL-1", 100)])
    result = engine.validate_draft()
    assert result.ok and result.data.totals.order_total == 55_000
    assert ("ORDER_VALUE_HIGH", "T2") in [(i.code, i.tier) for i in result.data.issues]


def u15(engine: OrderEngine) -> None:
    result = engine.upsert_draft(
        {"customer_id": "C-001", "lines": [{"sku_id": ATTA, "qty": 100}]},
        evidence=SpeechEvidence("Sharma ji 100 bag atta", 15, "turn-1", {ATTA: 100}),
    )
    assert result.ok
    result = engine.validate_draft()
    assert result.ok and result.data.requires_approval
    assert ("QTY_ANOMALY", "T2") in [(i.code, i.tier) for i in result.data.issues]
    assert any(
        slot.slot == "qty" and slot.sku_id == ATTA for slot in result.data.low_confidence_slots
    )
    assert result.data.next == "Re-ask only the listed slots before proceeding."
    same_turn = engine.validate_draft(
        evidence=SpeechEvidence("100 bag atta", 15, "turn-1", {ATTA: 100}),
    )
    assert same_turn.ok and same_turn.data.low_confidence_slots
    repeat = engine.validate_draft(
        evidence=SpeechEvidence("100 bag atta", 15, "turn-2", {ATTA: 100}),
    )
    assert repeat.ok and repeat.data.requires_approval and not repeat.data.low_confidence_slots


def u16(engine: OrderEngine, erp: FixtureErp) -> None:
    erp.documents["orders"]["A-1000"]["created_at"] = NOW - timedelta(minutes=6)
    erp.documents["orders"]["A-1000"]["status"] = "pending_approval"
    propose(engine, "C-001", [(PARLE, 2), (ATTA, 5)], "Sharma ji 2 case Parle-G and 5 bag atta")
    result = engine.validate_draft()
    assert result.ok and result.data.requires_approval
    assert ("DUPLICATE_SUSPECTED", "T2") in [(i.code, i.tier) for i in result.data.issues]
    assert result.data.next is not None and "QTY_ANOMALY" in result.data.next
    assert owner_approval_reason("QTY_ANOMALY", result.data.issues) == "possible duplicate"
    erp.documents["orders"]["A-1000"]["created_at"] = NOW - timedelta(minutes=31)
    expired = engine.validate_draft()
    assert expired.ok and all(issue.code != "DUPLICATE_SUSPECTED" for issue in expired.data.issues)


def u17(engine: OrderEngine, erp: FixtureErp) -> None:
    propose(engine, "C-001", [(ATTA, 5)], "Sharma ji 5 bag atta at 900 rupees")
    assert engine.draft is not None and engine.draft.lines[0].price == 420
    invalid = engine.upsert_draft(
        {"customer_id": "C-001", "lines": [{"sku_id": ATTA, "qty": 5, "price": 900}]}
    )
    assert not invalid.ok and invalid.code == "INVALID_STATE"
    assert engine.draft is not None
    engine.draft.readback_version = 1
    erp.documents["skus"][ATTA]["price"] = 430
    checked = engine.validate_draft()
    assert checked.ok and checked.data.totals.order_total == 2150
    assert engine.draft.version == 2 and engine.draft.readback_version is None


def u18(engine: OrderEngine) -> None:
    propose(
        engine, "C-001", [(ATTA, 25)], "Sharma ji pachaas bag atta", snr=10, observed={ATTA: 50}
    )
    result = engine.validate_draft()
    assert result.ok
    slot = next(s for s in result.data.low_confidence_slots if s.slot == "qty")
    assert slot.sku_id == ATTA and slot.confidence < 0.70
    propose(engine, "C-001", [(ATTA, 25)], "Sharma ji 25 bag atta", observed={})
    unchecked = engine.validate_draft()
    assert unchecked.ok
    assert any(s.slot == "qty" and s.confidence == 0.0 for s in unchecked.data.low_confidence_slots)
    missing = engine.upsert_draft({"customer_id": "C-001", "lines": [{"sku_id": ATTA}]})
    assert not missing.ok and missing.data.missing_quantity_sku_ids == [ATTA]


def u19(engine: OrderEngine) -> None:
    propose(engine, "C-001", [(ATTA, 1)], "Sharma ji ek bag atta", snr=15)
    clear = engine.validate_draft()
    assert clear.ok and not any(s.slot == "qty" for s in clear.data.low_confidence_slots)
    propose(engine, "C-001", [(ATTA, 1)], "Sharma ji ek bag atta", snr=3)
    result = engine.validate_draft()
    assert result.ok
    slot = next(s for s in result.data.low_confidence_slots if s.slot == "qty")
    assert slot.sku_id == ATTA and slot.confidence < 0.70


def u20(engine: OrderEngine) -> None:
    propose(engine, "C-001", [(ATTA, 20), (PARLE, 10)])
    assert engine.draft is not None
    engine.draft.readback_version = 1
    engine.draft.readback_at = NOW
    engine.draft.approved_version = 1
    result = engine.edit_draft_line({"sku_id": ATTA, "qty": 0})
    assert result.ok and result.data.version == 2 and result.data.total == 2400
    assert engine.draft.readback_version is None and engine.draft.readback_at is None
    assert engine.draft.approved_version is None
    removed = engine.edit_draft_line({"sku_id": PARLE, "qty": 0})
    assert removed.ok and removed.data.version == 3 and removed.data.lines == []
    assert removed.data.total == 0 and removed.data.state == "collecting"
    assert engine.validate_draft().code == "INVALID_STATE"


@pytest.mark.parametrize(
    "case",
    [
        u01,
        u02,
        u03,
        u04,
        u05,
        u06,
        u07,
        u08,
        u09,
        u10,
        u11,
        u12,
        u13,
        u14,
        u15,
        u16,
        u17,
        u18,
        u19,
        u20,
    ],
    ids=[f"U-{number:02}" for number in range(1, 21)],
)
def test_unit_case(case, engine: OrderEngine, erp: FixtureErp) -> None:
    if case in (u14, u16, u17):
        case(engine, erp)
    else:
        case(engine)


def test_golden_path_against_firestore(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")

    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = f"demo-wp21-{uuid4().hex[:12]}"
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    commit_seed(project)
    engine = OrderEngine(
        FirestoreConnector(project),
        load_pack("distributor_orders"),
        session_id="wp21-golden",
        draft_id="DR-0001",
        route=4,
    )
    golden_path(engine)
