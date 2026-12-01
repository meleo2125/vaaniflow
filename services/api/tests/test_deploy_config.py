"""Cloud settings: the gateway needs a Firestore target, and the Live client follows the backend."""

import pytest
from google.genai import types

from app.agent.live import live_http_options
from app.gateway import missing_setting


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "LIVE_MODEL",
        "FIRESTORE_EMULATOR_HOST",
        "GCP_PROJECT_ID",
        "GOOGLE_GENAI_USE_VERTEXAI",
    ):
        monkeypatch.delenv(name, raising=False)


def test_model_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GCP_PROJECT_ID", "p")
    assert missing_setting() == "LIVE_MODEL"


def test_a_firestore_target_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_MODEL", "m")
    assert missing_setting() == "GCP_PROJECT_ID or FIRESTORE_EMULATOR_HOST"


def test_the_emulator_alone_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_MODEL", "m")
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    assert missing_setting() is None


def test_a_project_alone_is_enough_in_the_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_MODEL", "m")
    monkeypatch.setenv("GCP_PROJECT_ID", "p")
    assert missing_setting() is None


def test_ai_studio_pins_the_beta_api_version() -> None:
    assert live_http_options() == types.HttpOptions(api_version="v1beta")


@pytest.mark.parametrize("flag", ["true", "TRUE", "1"])
def test_vertex_leaves_the_api_version_to_the_sdk(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", flag)
    assert live_http_options() is None


def test_vertex_flag_false_stays_on_ai_studio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    assert live_http_options() == types.HttpOptions(api_version="v1beta")
