import json
import socket
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from firebase_admin.firestore import Client
from google.cloud.firestore_v1.base_query import FieldFilter

from app.engine.trace import emit

ROOT = Path(__file__).resolve().parents[3]


def test_config_declares_contract_indexes() -> None:
    config = json.loads((ROOT / "firebase.json").read_text())
    indexes = json.loads((ROOT / config["firestore"]["indexes"]).read_text())
    assert {
        (index["collectionGroup"], tuple((f["fieldPath"], f["order"]) for f in index["fields"]))
        for index in indexes["indexes"]
        if index["queryScope"] == "COLLECTION"
    } == {
        ("trace_events", (("session_id", "ASCENDING"), ("ts", "ASCENDING"))),
        ("orders", (("customer_id", "ASCENDING"), ("created_at", "DESCENDING"))),
        ("approvals", (("status", "ASCENDING"), ("created_at", "ASCENDING"))),
    }


def test_emit_is_readable_by_session_in_emulator(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")

    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-no-project")
    session_id = f"wp12-{uuid4().hex}"
    first = emit(session_id, "tool_call", "agent", "find_customer", "ok", 0, {})
    second = emit(session_id, "tool_result", "system", "find_customer", "ok", 17, {"matches": 2})

    client = Client(project="demo-no-project")
    try:
        events = list(
            client.collection("trace_events")
            .where(filter=FieldFilter("session_id", "==", session_id))
            .order_by("ts")
            .stream()
        )
        assert [event.id for event in events] == [first, second]
        result = events[1].to_dict()
        assert result is not None
        ts = result.pop("ts")
        assert ts.utcoffset() == timedelta(0)
        assert result == {
            "session_id": session_id,
            "kind": "tool_result",
            "actor": "system",
            "name": "find_customer",
            "status": "ok",
            "latency_ms": 17,
            "detail": {"matches": 2},
        }
    finally:
        client.close()
