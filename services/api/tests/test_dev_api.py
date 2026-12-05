# ruff: noqa: F811
"""REST endpoints from contracts/ws_protocol.md: owner resolves an approval, reset the demo data."""

import socket
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from firebase_admin.firestore import Client

from app.engine import approvals, seed
from app.main import app
from tests.test_approvals import Session
from tests.test_approvals import session as approval_session  # noqa: F401

TOKEN = {"X-Demo-Token": "synthetic-test"}
OWNER_TOKEN = {"X-Owner-Token": "synthetic-owner"}
APPROVE = {"decision": "approve", "by": "O-01"}


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_TOKEN", "synthetic-test")
    monkeypatch.setenv("OWNER_TOKEN", "synthetic-owner")
    monkeypatch.delenv("ALLOW_SEED_RESET", raising=False)


@pytest.fixture
def api() -> TestClient:
    return TestClient(app)


@pytest.mark.parametrize("headers", [{}, {"X-Demo-Token": "wrong"}])
def test_reset_needs_the_demo_token(api: TestClient, headers: dict) -> None:
    assert api.post("/api/seed/reset", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "headers", [{}, {"X-Owner-Token": "wrong"}, {"X-Demo-Token": "synthetic-test"}]
)
def test_resolving_needs_the_owner_token_not_the_rep_token(api: TestClient, headers: dict) -> None:
    done = api.post("/api/approvals/AP-0007/resolve", json=APPROVE, headers=headers)
    assert done.status_code == 401


def test_resolving_is_closed_when_no_owner_token_is_configured(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OWNER_TOKEN")
    done = api.post("/api/approvals/AP-0007/resolve", json=APPROVE, headers={"X-Owner-Token": ""})
    assert done.status_code == 401


def test_only_the_owner_resolves(api: TestClient) -> None:
    body = {"decision": "approve", "by": "R-01"}
    assert (
        api.post("/api/approvals/AP-0007/resolve", json=body, headers=OWNER_TOKEN).status_code
        == 403
    )


def test_decision_must_be_approve_or_reject(api: TestClient) -> None:
    body = {"decision": "maybe", "by": "O-01"}
    assert (
        api.post("/api/approvals/AP-0007/resolve", json=body, headers=OWNER_TOKEN).status_code
        == 422
    )


def test_owner_approves_in_the_erp_once(
    api: TestClient,
    approval_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = approval_session
    monkeypatch.setattr(approvals, "_client", session.client)
    session.golden()
    assert session.ask_owner().data.approval_id == "AP-0007"
    done = api.post("/api/approvals/AP-0007/resolve", json=APPROVE, headers=OWNER_TOKEN)
    assert done.status_code == 200 and done.json() == {"code": "OK", "decision": "approve"}
    approval = session.doc("approvals", "AP-0007")
    assert approval["status"] == "approved" and approval["resolved_via"] == "erp"
    assert session.events[-1]["status"] == "approved"
    again = api.post("/api/approvals/AP-0007/resolve", json=APPROVE, headers=OWNER_TOKEN)
    assert again.status_code == 409 and again.json()["code"] == "ALREADY_RESOLVED"


def test_owner_rejects_in_the_erp(
    api: TestClient,
    approval_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = approval_session
    monkeypatch.setattr(approvals, "_client", session.client)
    session.golden()
    session.ask_owner()
    body = {"decision": "reject", "by": "O-01"}
    assert (
        api.post("/api/approvals/AP-0007/resolve", json=body, headers=OWNER_TOKEN).status_code
        == 200
    )
    assert session.doc("orders", "A-1042")["status"] == "rejected"
    assert session.reserved("SKU-ATTA-10") == 0


def test_unknown_approval_is_not_found(
    api: TestClient,
    approval_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(approvals, "_client", approval_session.client)
    missing = api.post("/api/approvals/AP-9999/resolve", json=APPROVE, headers=OWNER_TOKEN)
    assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"


def test_reset_is_off_unless_enabled(api: TestClient) -> None:
    assert api.post("/api/seed/reset", headers=TOKEN).status_code == 404


@pytest.fixture
def emulator(monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:
    try:
        with socket.create_connection(("127.0.0.1", 8081), timeout=1):
            pass
    except OSError as exc:
        pytest.skip(f"Local Firestore emulator on port 8081 unavailable ({exc.strerror})")
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = f"demo-reset-{uuid4().hex[:12]}"
    monkeypatch.setenv("GCP_PROJECT_ID", project)
    seed.commit_seed(project)
    client = Client(project=project)
    try:
        yield client
    finally:
        client.close()


def test_reset_restores_the_baseline_after_a_take(
    api: TestClient, emulator: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALLOW_SEED_RESET", "true")
    emulator.collection("customers").document("C-001").update({"outstanding": 46_500})
    emulator.collection("orders").document("A-1042").set({"status": "confirmed"})
    emulator.collection("counters").document("orders").set({"last": 1042})
    done = api.post("/api/seed/reset", headers=TOKEN)
    assert done.status_code == 200 and done.json()["seeded"]["customers"] == 8
    assert (
        emulator.collection("customers").document("C-001").get().to_dict()["outstanding"] == 33_600
    )
    assert not emulator.collection("orders").document("A-1042").get().exists
    assert not emulator.collection("counters").document("orders").get().exists


class FakeCloud:
    """Records writes so a remote reset can be checked without a Firestore."""

    def __init__(self, project: str) -> None:
        self.deleted: list[str] = []
        self.written = 0
        self.committed = False

    def batch(self) -> "FakeCloud":
        return self

    def collection(self, name: str) -> "FakeCloud":
        return self

    def document(self, name: str) -> str:
        return name

    def stream(self) -> list:
        return []

    def set(self, ref: str, record: dict) -> None:
        self.written += 1

    def commit(self) -> None:
        self.committed = True

    def close(self) -> None:
        pass


def test_remote_reset_needs_the_explicit_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    fake = FakeCloud("p")
    monkeypatch.setattr(seed, "Client", lambda project: fake)
    with pytest.raises(ValueError, match="loopback Firestore emulator"):
        seed.commit_seed("p", reset=True)
    assert not fake.committed
    counts = seed.commit_seed("p", reset=True, allow_remote=True)
    assert fake.committed and fake.written == sum(counts.values())


def test_remote_reset_still_refuses_a_non_loopback_emulator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "10.0.0.5:8081")
    with pytest.raises(ValueError, match="loopback Firestore emulator"):
        seed.commit_seed("p", reset=True, allow_remote=True)


def test_demo_approval_is_off_unless_it_is_exactly_true(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for value in ("", "1", "yes", "false", "TRUE-ish"):
        monkeypatch.setenv("DEMO_OWNER_APPROVAL", value)
        done = api.post("/api/approvals/AP-9999/resolve", json=APPROVE)
        assert done.status_code == 401, value
        assert "demoApproval" not in api.get("/api/web-config").json()


def test_demo_approval_lets_a_visitor_act_as_the_owner_on_the_demo_screen(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_OWNER_APPROVAL", "true")
    assert api.get("/api/web-config").json()["demoApproval"] == "true"
    missing = api.post("/api/approvals/AP-9999/resolve", json=APPROVE)
    assert missing.status_code == 404  # reached the engine, no token needed
    rep = api.post("/api/approvals/AP-9999/resolve", json={"decision": "approve", "by": "R-01"})
    assert rep.status_code == 403  # still only the owner's decision


def test_demo_approval_opens_nothing_else(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_OWNER_APPROVAL", "true")
    assert api.post("/api/ops/ask", json={"question": "x"}).status_code == 401
    assert api.post("/api/seed/reset").status_code == 401
