import hashlib
import hmac
import json
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.connectors import whatsapp
from app.engine import approvals
from app.main import app

PATH = "/webhooks/whatsapp"
SECRET = "synthetic-signing-value"
OWNER = "15550100123"


@pytest.fixture(autouse=True)
def reset_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WA_APP_SECRET", SECRET)
    monkeypatch.setenv("WA_VERIFY_TOKEN", "synthetic-verification-value")
    monkeypatch.setenv("OWNER_WHATSAPP", "+1 555-010-0123")
    monkeypatch.setattr(whatsapp, "seen_messages", set())


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock()
    monkeypatch.setattr(approvals, "resolve_approval", mock)
    return mock


def button(reply_id: str = "approve:AP-0007") -> dict:
    return {
        "id": "wamid.synthetic",
        "from": OWNER,
        "type": "interactive",
        "interactive": {"type": "button_reply", "button_reply": {"id": reply_id}},
    }


def post(*, valid: bool = True, **value: list) -> httpx.Response:
    body = json.dumps({"entry": [{"changes": [{"field": "messages", "value": value}]}]}).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return TestClient(app).post(
        PATH,
        content=body if valid else body + b" ",
        headers={"X-Hub-Signature-256": f"sha256={signature}"},
    )


def test_verification_handshake() -> None:
    params = {
        "hub.mode": "subscribe",
        "hub.verify_token": "synthetic-verification-value",
        "hub.challenge": "123456",
    }
    response = TestClient(app).get(PATH, params=params)
    assert response.status_code == 200
    assert response.text == "123456"
    params["hub.verify_token"] = "wrong"
    assert TestClient(app).get(PATH, params=params).status_code == 403


def test_invalid_signature(resolver: Mock) -> None:
    assert post(valid=False, messages=[button()]).status_code == 403
    assert TestClient(app).post(PATH, content=b"{}").status_code == 403
    resolver.assert_not_called()


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_valid_signature_and_button_reply(decision: str, resolver: Mock) -> None:
    assert post(messages=[button(f"{decision}:AP-0007")]).status_code == 200
    resolver.assert_called_once_with("AP-0007", decision, via="whatsapp")


def test_duplicate_message_id(resolver: Mock) -> None:
    message = button()
    assert post(messages=[message, message]).status_code == 200
    assert post(messages=[message]).status_code == 200
    resolver.assert_called_once_with("AP-0007", "approve", via="whatsapp")


def test_status_callback_ignored(resolver: Mock) -> None:
    assert post(statuses=[{"id": "wamid.synthetic", "status": "delivered"}]).status_code == 200
    resolver.assert_not_called()
    assert not whatsapp.seen_messages


def test_non_owner_and_unknown_button_ignored(resolver: Mock) -> None:
    outsider = {**button(), "from": "15550100124"}
    assert post(messages=[outsider, button("invalid:AP-0007")]).status_code == 200
    resolver.assert_not_called()


def test_two_deliveries_of_one_tap_at_the_same_time_resolve_once(resolver: Mock) -> None:
    """WhatsApp can deliver a webhook twice at once; each runs in its own thread."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    resolver.side_effect = lambda *args, **kwargs: (time.sleep(0.2), "OK")[1]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: whatsapp._resolve_button(button(), 0.0), range(2)))
    assert resolver.call_count == 1
    assert results.count("AP-0007") == 1


def test_a_tap_whose_resolution_crashed_can_be_sent_again(resolver: Mock) -> None:
    resolver.side_effect = [RuntimeError("firestore down"), "OK"]
    with pytest.raises(RuntimeError):
        whatsapp._resolve_button(button(), 0.0)
    assert whatsapp._resolve_button(button(), 0.0) == "AP-0007"
