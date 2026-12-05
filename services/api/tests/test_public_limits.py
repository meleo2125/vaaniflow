"""D-95: the public session token opens limited rep sessions and nothing else."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import gateway
from app.limits import LIMITS, PublicSessionLimits
from app.main import app


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PUBLIC_MAX_SESSIONS", "PUBLIC_STARTS_PER_MINUTE", "PUBLIC_SESSION_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEMO_TOKEN", "team-secret")
    monkeypatch.setenv("PUBLIC_SESSION_TOKEN", "page-token")
    monkeypatch.setenv("LIVE_MODEL", "model")
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-limits")
    LIMITS.__init__()  # type: ignore[misc]


def test_three_sessions_at_once_and_the_fourth_is_turned_away() -> None:
    limits = PublicSessionLimits(Clock())
    assert [limits.admit(f"10.0.0.{n}") for n in range(3)] == [None, None, None]
    assert "busy" in (limits.admit("10.0.0.9") or "")
    limits.release("10.0.0.0")
    assert limits.admit("10.0.0.9") is None


def test_five_starts_a_minute_from_one_address_then_the_window_moves() -> None:
    clock = Clock()
    limits = PublicSessionLimits(clock)
    for _ in range(5):
        assert limits.admit("1.2.3.4") is None
        limits.release("1.2.3.4")
    assert "Too many" in (limits.admit("1.2.3.4") or "")
    assert limits.admit("5.6.7.8") is None  # another address is not affected
    limits.release("5.6.7.8")
    clock.now += 61
    assert limits.admit("1.2.3.4") is None


def test_a_refused_start_is_not_counted_as_open() -> None:
    limits = PublicSessionLimits(Clock())
    for n in range(3):
        limits.admit(f"a{n}")
    assert limits.admit("b") is not None
    for n in range(3):
        limits.release(f"a{n}")
    limits.release("a0")  # a stray release never goes below zero
    assert limits.admit("b") is None


def test_the_limits_can_be_set_by_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_MAX_SESSIONS", "1")
    limits = PublicSessionLimits(Clock())
    assert limits.admit("a") is None and limits.admit("b") is not None
    monkeypatch.setenv("PUBLIC_MAX_SESSIONS", "not a number")
    assert PublicSessionLimits(Clock()).admit("a") is None


def test_one_address_cannot_hold_every_place() -> None:
    limits = PublicSessionLimits(Clock())
    assert limits.admit("a") is None and limits.admit("a") is None
    assert "already" in (limits.admit("a") or "")  # two idle tabs from one address are enough
    assert limits.admit("b") is None  # the third place is still free for someone else
    limits.release("a")
    assert limits.admit("a") is None


def url() -> str:
    return f"/ws/rep?session_id={uuid4()}&rep_id=R-01&pack=distributor_orders"


def test_the_web_config_publishes_only_the_public_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(app) as client:
        config = client.get("/api/web-config").json()
    assert config["sessionToken"] == "page-token"
    assert "team-secret" not in str(config)
    monkeypatch.delenv("PUBLIC_SESSION_TOKEN")
    with TestClient(app) as client:
        assert "sessionToken" not in client.get("/api/web-config").json()


def test_a_busy_demo_says_so_and_closes_politely(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLIC_MAX_SESSIONS", "0")
    with (
        TestClient(app) as client,
        client.websocket_connect(url(), subprotocols=["vaaniflow", "vaaniflow.page-token"]) as ws,
    ):
        message = ws.receive_json()
        assert message["type"] == "error" and "busy" in message["message"]


def test_the_public_token_does_not_open_other_endpoints() -> None:
    with TestClient(app) as client:
        reset = client.post("/api/seed/reset", headers={"X-Demo-Token": "page-token"})
        assert reset.status_code in (401, 404)
        owner = client.post(
            "/api/approvals/AP-0001/resolve", headers={"X-Owner-Token": "page-token"}
        )
        assert owner.status_code == 401


def test_a_wrong_token_is_still_refused_and_the_team_token_is_not_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUBLIC_MAX_SESSIONS", "0")

    class Ws:
        headers = {"x-demo-token": "team-secret"}
        query_params: dict[str, str] = {}
        scope: dict = {}

    assert gateway._authorized(Ws()) and not gateway._is_public(Ws())  # type: ignore[arg-type]
    Ws.headers = {"x-demo-token": "page-token"}
    assert gateway._authorized(Ws()) and gateway._is_public(Ws())  # type: ignore[arg-type]
    Ws.headers = {"x-demo-token": "nope"}
    assert not gateway._authorized(Ws())  # type: ignore[arg-type]


def test_the_address_is_the_last_one_cloud_run_appended() -> None:
    class Ws:
        headers = {"x-forwarded-for": "6.6.6.6, 203.0.113.9"}
        client = None

    assert gateway._client_address(Ws()) == "203.0.113.9"  # type: ignore[arg-type]
    Ws.headers = {}
    assert gateway._client_address(Ws()) == "unknown"  # type: ignore[arg-type]


def test_a_public_session_ends_at_its_time_limit_and_frees_its_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import socket
    from contextlib import asynccontextmanager

    from app.engine.seed import commit_seed

    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")
    project = f"demo-limit-{uuid4().hex[:12]}"
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    monkeypatch.setenv("PUBLIC_SESSION_SECONDS", "1")
    commit_seed(project)

    @asynccontextmanager
    async def open_live(*args: object, **kwargs: object):
        yield object()

    async def never_ends(self: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(gateway, "open_live", open_live)
    monkeypatch.setattr(gateway.TypedSession, "run", never_ends)
    with (
        TestClient(app) as client,
        client.websocket_connect(url(), subprotocols=["vaaniflow", "vaaniflow.page-token"]) as ws,
    ):
        ws.send_json(
            {"type": "start", "pack": "distributor_orders", "rep_id": "R-01", "device": "test"}
        )
        assert ws.receive_json()["type"] == "session.ready"
        message = ws.receive_json()
        assert message["type"] == "error" and "time limit" in message["message"]
    assert LIMITS._open == 0


def test_the_words_go_to_the_private_log_only_when_asked(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from app.engine.trace import conversation_detail

    monkeypatch.delenv("TRACE_CONVERSATION", raising=False)
    monkeypatch.delenv("LOG_CONVERSATION", raising=False)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        detail = conversation_detail("Sharma ji 5 bag atta", speaker="rep")
    assert detail == {"chars": 20} and "Sharma" not in caplog.text
    monkeypatch.setenv("LOG_CONVERSATION", "true")
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        detail = conversation_detail("Sharma ji 5 bag atta", speaker="rep")
    assert detail == {"chars": 20}  # still nothing public
    assert "Conversation [rep]: Sharma ji 5 bag atta" in caplog.text


def _emulator(monkeypatch: pytest.MonkeyPatch) -> str:
    import socket

    from app.engine.seed import commit_seed

    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")
    project = f"demo-limit-{uuid4().hex[:12]}"
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    commit_seed(project)
    return project


def _public(session_id: str) -> str:
    return f"/ws/rep?session_id={session_id}&rep_id=R-01&pack=distributor_orders"


START = {"type": "start", "pack": "distributor_orders", "rep_id": "R-01", "device": "test"}
PUBLIC = ["vaaniflow", "vaaniflow.page-token"]


def test_a_socket_that_never_says_start_is_dropped_and_frees_its_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PUBLIC_START_SECONDS", "1")
    with (
        TestClient(app) as client,
        client.websocket_connect(url(), subprotocols=PUBLIC) as ws,
    ):
        message = ws.receive_json()
        assert message["type"] == "error" and "start" in message["message"]
    assert LIMITS._open == 0


def test_a_session_id_that_already_has_orders_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo checks only the session id, so one visitor must not adopt another one's."""
    from google.cloud.firestore import Client

    project = _emulator(monkeypatch)
    victim = str(uuid4())
    seed = Client(project=project)
    seed.collection("orders").document("A-9001").set({"session_id": victim, "status": "confirmed"})
    seed.close()
    with (
        TestClient(app) as client,
        client.websocket_connect(_public(victim), subprotocols=PUBLIC) as ws,
    ):
        ws.send_json(START)
        message = ws.receive_json()
        assert message["type"] == "error" and "already in use" in message["message"]
    assert LIMITS._open == 0


def test_a_session_id_that_is_open_right_now_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from contextlib import asynccontextmanager

    _emulator(monkeypatch)

    @asynccontextmanager
    async def open_live(*args: object, **kwargs: object):
        yield object()

    async def never_ends(self: object) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(gateway, "open_live", open_live)
    monkeypatch.setattr(gateway.TypedSession, "run", never_ends)
    shared = str(uuid4())
    with TestClient(app) as client:
        with client.websocket_connect(_public(shared), subprotocols=PUBLIC) as first:
            first.send_json(START)
            assert first.receive_json()["type"] == "session.ready"
            with client.websocket_connect(_public(shared), subprotocols=PUBLIC) as second:
                second.send_json(START)
                message = second.receive_json()
                assert message["type"] == "error" and "already in use" in message["message"]
        # Closing the first frees the id again for a fresh start.
        with client.websocket_connect(_public(str(uuid4())), subprotocols=PUBLIC) as third:
            third.send_json(START)
            assert third.receive_json()["type"] == "session.ready"
