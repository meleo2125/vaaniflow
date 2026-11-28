from collections.abc import AsyncIterator
from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from google.genai import errors, types
from starlette.websockets import WebSocketDisconnect

from spikes.sp3 import main

TOKEN = "synthetic-sp3-test"
AUTH = {"X-Demo-Token": TOKEN}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("DEMO_TOKEN", TOKEN)
    monkeypatch.delenv("K_SERVICE", raising=False)
    return TestClient(main.app)


def test_echo_cloud_transports(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/health").json()["status"] == "ok"
    query_url = f"/ws/echo?token={TOKEN}"
    with client.websocket_connect(query_url) as ws:
        ws.send_bytes(bytes(640))
        assert ws.receive_bytes() == bytes(640)

    monkeypatch.setenv("K_SERVICE", "synthetic-sp3-service")
    with pytest.raises(WebSocketDisconnect) as denied, client.websocket_connect(query_url):
        pass
    assert denied.value.code == 1008

    with client.websocket_connect("/ws/echo", headers=AUTH) as ws:
        ws.send_bytes(bytes(640))
        assert ws.receive_bytes() == bytes(640)
        ws.send_text("text")
        with pytest.raises(WebSocketDisconnect) as unsupported:
            ws.receive_bytes()
        assert unsupported.value.code == 1003

    with client.websocket_connect("/ws/echo", subprotocols=["sp3", f"sp3.{TOKEN}"]) as ws:
        assert ws.accepted_subprotocol == "sp3"
        ws.send_bytes(bytes(640))
        assert ws.receive_bytes() == bytes(640)


def test_live_probe(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "synthetic-key")
    monkeypatch.setenv("LIVE_MODEL", "synthetic-model")
    timing = {"session_setup_ms": 20.0, "first_audio_ms": 30.0}
    upstream = AsyncMock(return_value=timing)
    monkeypatch.setattr(main, "first_audio", upstream)

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws/live-probe"):
        pass
    upstream.assert_not_awaited()
    with client.websocket_connect("/ws/live-probe", headers=AUTH) as ws:
        assert ws.receive_json() == timing
        assert ws.receive()["code"] == 1000
    upstream.assert_awaited_once()

    upstream.side_effect = errors.APIError(1008, {"message": "synthetic upstream error body"})
    with client.websocket_connect("/ws/live-probe", headers=AUTH) as ws:
        assert ws.receive_json() == {
            "error": "live_upstream_failed",
            "kind": "APIError",
            "upstream_code": 1008,
        }
        assert ws.receive()["code"] == 1011


async def test_live_timing_uses_first_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock()
    session.send_realtime_input = AsyncMock()

    async def receive() -> AsyncIterator[types.LiveServerMessage]:
        for part in (
            types.Part(text="synthetic text"),
            types.Part(inline_data=types.Blob(mime_type="audio/pcm", data=b"\0\0")),
        ):
            yield types.LiveServerMessage(
                server_content=types.LiveServerContent(model_turn=types.Content(parts=[part]))
            )
        pytest.fail("Probe should finish at the first audio chunk")

    session.receive = receive
    sdk_client = MagicMock()
    sdk_client.aio = nullcontext(sdk_client)
    sdk_client.live.connect.return_value = nullcontext(session)
    make_client = MagicMock(return_value=sdk_client)
    monkeypatch.setattr(main.genai, "Client", make_client)

    result = await main.first_audio("synthetic-key", "synthetic-model")

    assert result is not None
    assert result["session_setup_ms"] >= 0
    assert result["first_audio_ms"] >= 0
    make_client.assert_called_once_with(api_key="synthetic-key", vertexai=False)
    sdk_client.live.connect.assert_called_once_with(
        model="synthetic-model",
        config=types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO]),
    )
    session.send_realtime_input.assert_awaited_once_with(text="Say hello in one short sentence.")


@pytest.mark.parametrize("read_fails", [False, True])
def test_firestore_probe_cleans_scratch_documents(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, read_fails: bool
) -> None:
    database = MagicMock()
    docs = []
    for index in range(20):
        doc = MagicMock()
        doc.set = AsyncMock()
        doc.get = AsyncMock(return_value=MagicMock())
        doc.get.return_value.to_dict.return_value = {"synthetic_index": index}
        docs.append(doc)
    if read_fails:
        docs[0].get.side_effect = RuntimeError("synthetic upstream failure")
    collection = database.collection.return_value
    collection.document.side_effect = docs
    batch = database.batch.return_value
    batch.commit = AsyncMock()
    monkeypatch.setattr(main, "firestore_client", lambda: database)

    assert client.get("/probe/firestore").status_code == 403
    database.collection.assert_not_called()
    response = client.get("/probe/firestore", headers=AUTH)

    assert response.status_code == (502 if read_fails else 200)
    if read_fails:
        assert response.json() == {
            "error": {"stage": "read", "kind": "RuntimeError"},
            "cleanup_failed": False,
        }
    else:
        data = response.json()
        assert data["samples"] == 20
        for operation in ("read", "write"):
            assert 0 <= data[operation]["p50_ms"] <= data[operation]["p95_ms"]
        for index, doc in enumerate(docs):
            doc.set.assert_awaited_once_with({"synthetic_index": index}, retry=None, timeout=5)
            doc.get.assert_awaited_once_with(retry=None, timeout=5)

    assert database.collection.call_args.args == ("sp3_scratch",)
    assert len({call.args[0] for call in collection.document.call_args_list}) == 20
    assert [call.args[0] for call in batch.delete.call_args_list] == docs
    batch.commit.assert_awaited_once_with(timeout=5)
