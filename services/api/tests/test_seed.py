import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from app.connectors.firestore import ErpConnector, FirestoreConnector
from app.engine import seed

ROOT = Path(__file__).resolve().parents[3]


def test_seed_documents_match_demo_baseline() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    documents = seed.load_seed_documents(now)
    assert len(documents["customers"]) == 8
    assert len(documents["skus"]) == 12
    assert documents["customers"]["C-001"]["credit_limit"] == 40_000
    assert documents["customers"]["C-001"]["outstanding"] == 33_600
    assert documents["skus"]["SKU-ATTA-10"]["stock"] == 200
    assert documents["skus"]["SKU-PARLEG-12"]["stock"] == 80
    assert documents["skus"]["SKU-MAGGI-12"]["stock"] == 6
    assert documents["skus"]["SKU-OLD-BISC"]["substitute_sku_id"] == "SKU-PARLEG-12"

    history = [order for ref, order in documents["orders"].items() if ref.startswith("A-10")]
    assert len(history) == 10
    for order in history:
        assert order["created_at"] < now - timedelta(hours=24)
        assert "hours_ago" not in order
        assert sum(line["line_total"] for line in order["lines"]) == order["total"]
    assert documents["orders"]["A-1000"]["created_at"] == now - timedelta(hours=30)
    assert documents["orders"]["A-1000"]["lines"][0]["unit"] == "bag"
    assert documents["orders"]["A-0903"]["total"] == 15_360
    assert documents["deliveries"]["A-0903"]["cod_expected"] == 5_000


def test_seed_reset_requires_local_emulator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    with pytest.raises(ValueError, match="loopback Firestore emulator"):
        seed.commit_seed("demo-wp11", reset=True)


def test_seed_emulator_reads_back_credit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = f"demo-wp11-{uuid4().hex[:12]}"
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")

    previous_take = seed.load_seed_documents(datetime.now(UTC))
    previous_take["customers"]["C-001"]["outstanding"] = 46_500
    previous_take["orders"]["A-1042"] = previous_take["orders"]["A-1000"].copy()
    with monkeypatch.context() as patch:
        patch.setattr(seed, "load_seed_documents", lambda now: previous_take)
        seed.commit_seed(project)

    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "seed.py"), "--reset", "--project", project],
        check=True,
        timeout=30,
    )
    connector: ErpConnector = FirestoreConnector(project)
    customer = connector.get_customer("C-001")
    assert customer is not None
    assert customer["customer_id"] == "C-001"
    assert customer["outstanding"] == 33_600
    assert type(customer["outstanding"]) is int
    assert connector.get_customer("C-MISSING") is None
    assert connector.get_order("A-1042") is None
    delivery = connector.get_delivery("A-0903")
    assert delivery is not None
    assert delivery["cod_expected"] == 5_000
    assert len(connector.list_customers()) == 8
    assert len(connector.list_skus()) == 12
