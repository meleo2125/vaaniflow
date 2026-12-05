"""A failed session says why in the server log (the client only gets INTERNAL_ERROR)."""

import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import gateway
from app.main import app


def test_the_log_names_the_failure_not_just_its_class(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DEMO_TOKEN", "synthetic-test")
    monkeypatch.setenv("LIVE_MODEL", "model")
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-errors")

    def broken(pack_id: str) -> None:
        raise RuntimeError("pack file missing: packs/x")

    monkeypatch.setattr(gateway, "load_pack", broken)
    with (
        caplog.at_level(logging.WARNING),
        TestClient(app) as client,
        client.websocket_connect(
            f"/ws/rep?session_id={uuid4()}&rep_id=R-01&pack=distributor_orders",
            subprotocols=["vaaniflow", "vaaniflow.synthetic-test"],
        ) as ws,
    ):
        ws.send_json({"type": "start", "pack": "distributor_orders", "rep_id": "R-01"})
        assert ws.receive_json()["code"] == "INTERNAL_ERROR"
    assert "RuntimeError: pack file missing: packs/x" in caplog.text
