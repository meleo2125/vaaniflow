"""The browser learns which Firestore to read from the API, not from the build."""

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_cloud_config_has_the_project_and_the_public_web_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    monkeypatch.setenv("FIREBASE_WEB_API_KEY", "public-web-key")
    response = client.get("/api/web-config")
    assert response.status_code == 200
    assert response.json() == {"projectId": "demo-project", "apiKey": "public-web-key"}


def test_the_key_is_left_out_when_not_set(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    monkeypatch.delenv("FIREBASE_WEB_API_KEY", raising=False)
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    assert client.get("/api/web-config").json() == {"projectId": "demo-project"}


def test_the_emulator_is_named_when_the_api_uses_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    assert client.get("/api/web-config").json() == {
        "projectId": "demo-no-project",
        "emulatorHost": "127.0.0.1:8081",
    }


def test_no_secret_is_ever_in_the_config(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("DEMO_TOKEN", "OWNER_TOKEN", "WA_ACCESS_TOKEN", "WA_APP_SECRET"):
        monkeypatch.setenv(name, f"secret-{name}")
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    assert "secret-" not in client.get("/api/web-config").text
