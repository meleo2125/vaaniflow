"""A secret stored with a trailing newline (the Cloud Run OWNER_TOKEN had one) must still match."""

import pytest
from fastapi.testclient import TestClient

from app.tokens import env_token


def test_env_token_strips_whitespace_and_treats_blank_as_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("T", " abc\n")
    assert env_token("T") == "abc"
    monkeypatch.setenv("T", "\n")
    assert env_token("T") is None
    monkeypatch.delenv("T")
    assert env_token("T") is None


def test_the_owner_token_with_a_trailing_newline_still_opens_the_owner_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import app

    monkeypatch.setenv("OWNER_TOKEN", "owner-secret\n")
    monkeypatch.delenv("OPS_MODEL", raising=False)
    with TestClient(app) as client:
        ok = client.post(
            "/api/ops/ask", json={"question": "x"}, headers={"X-Owner-Token": "owner-secret"}
        )
        assert ok.status_code == 503, "authorized, then stopped by missing OPS settings"
        bad = client.post(
            "/api/ops/ask", json={"question": "x"}, headers={"X-Owner-Token": "owner-secret\n"[:5]}
        )
        assert bad.status_code == 401


def test_the_demo_token_with_a_trailing_newline_still_resets_and_connects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.gateway import _authorized

    class Ws:
        headers = {"x-demo-token": "rep-secret"}
        query_params: dict[str, str] = {}
        scope: dict = {}

    monkeypatch.setenv("DEMO_TOKEN", "rep-secret\n")
    assert _authorized(Ws())  # type: ignore[arg-type]
    monkeypatch.setenv("DEMO_TOKEN", "\n")
    assert not _authorized(Ws())  # type: ignore[arg-type]
