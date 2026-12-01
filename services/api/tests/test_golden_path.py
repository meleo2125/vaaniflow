"""The scripted golden-path runner, against a fake gateway that replays the protocol events."""

import asyncio
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "golden_path.py"
spec = importlib.util.spec_from_file_location("golden_path", SCRIPT)
assert spec and spec.loader
golden = importlib.util.module_from_spec(spec)
spec.loader.exec_module(golden)

READY = {"type": "session.ready", "session_id": "s", "model": "m", "pack": "distributor_orders"}
LISTENING = {"type": "state", "value": "listening"}


def draft(lines, total, projected=None, issues=()):
    return {
        "type": "draft.update",
        "draft": {
            "customer": {"customer_id": "C-001", "name": "Sharma General Store"},
            "lines": [{"sku_id": s, "qty": q} for s, q in lines],
            "total": total,
            "credit": {
                "limit": 40000,
                "outstanding": 33600,
                "projected": projected or 33600 + total,
            },
            "issues": [{"code": code, "tier": "T2"} for code in issues],
        },
    }


def agent(text):
    return {"type": "transcript.agent", "text": text, "final": True}


class FakeGateway:
    """Answers each typed line like the real gateway would on the golden path."""

    def __init__(self, credit_flag: bool = True) -> None:
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.credit_flag = credit_flag
        self.turns = 0
        self.sent: list[str] = []
        self.inbox.put_nowait(READY)

    async def send(self, raw: str) -> None:
        frame = json.loads(raw)
        if frame["type"] != "text":
            return
        self.sent.append(frame["text"])
        self.turns += 1
        for event in self.replies()[self.turns - 1]:
            self.inbox.put_nowait(event)

    async def recv(self) -> str:
        return json.dumps(await self.inbox.get())

    def replies(self) -> list[list[dict]]:
        issues = ["CREDIT_LIMIT_EXCEEDED"] if self.credit_flag else []
        return [
            [
                draft([("SKU-ATTA-10", 8), ("SKU-PARLEG-12", 10)], 5760),
                agent(
                    "Sharma General Store: 8 bag Atta, 10 case Parle-G, "
                    "total Rs 5,760. Confirm karun?"
                ),
                LISTENING,
            ],
            [
                draft([("SKU-ATTA-10", 25), ("SKU-PARLEG-12", 10)], 12900, 46500, issues),
                agent("Credit limit paar ho raha hai. Owner se approval maangu?"),
                LISTENING,
            ],
            [
                {"type": "approval.update", "approval_id": "AP-0007", "status": "pending"},
                {"type": "order.update", "order_id": "A-1042", "status": "pending_approval"},
                agent("Owner ko bhej diya."),
                LISTENING,
            ],
            [
                {"type": "order.update", "order_id": "A-1042", "status": "confirmed"},
                agent("Order A-1042 ho gaya."),
                LISTENING,
            ],
            [
                {"type": "order.update", "order_id": "A-1042", "status": "undone"},
                agent("Order wapas ho gaya."),
                LISTENING,
            ],
        ]

    async def owner_taps(self) -> None:
        self.inbox.put_nowait(
            {"type": "approval.update", "approval_id": "AP-0007", "status": "approved"}
        )
        self.inbox.put_nowait(agent("Approval aa gaya. Total Rs 12,900. Confirm karun?"))
        self.inbox.put_nowait(LISTENING)


def run(gateway: FakeGateway, **kwargs) -> list[dict]:
    async def owner(approval_id: str) -> None:
        assert approval_id == "AP-0007"
        await gateway.owner_taps()

    stock = iter(
        [{"atta": 200, "parle": 80, "outstanding": 33600}] * 1
        + [{"atta": 175, "parle": 70, "outstanding": 46500}]
        + [{"atta": 200, "parle": 80, "outstanding": 33600}]
    )
    return asyncio.run(golden.run(gateway, owner, lambda: next(stock), **kwargs))


def results(checks: list[dict]) -> dict[str, dict]:
    return {check["check"]: check for check in checks}


def test_full_run_passes_every_check_with_measured_values() -> None:
    gateway = FakeGateway()
    checks = run(gateway)
    by_name = results(checks)
    assert all(check["ok"] for check in checks), [c for c in checks if not c["ok"]]
    assert gateway.sent == [
        golden.LINES[0],
        golden.LINES[1],
        golden.LINES[2],
        golden.LINES[3],
        golden.LINES[4],
    ]
    assert by_name["readback_after_approval_ms"]["value"] >= 0
    assert by_name["order_confirmed"]["value"] == "A-1042"
    assert by_name["stock_after_commit"]["value"] == {
        "atta": 175,
        "parle": 70,
        "outstanding": 46500,
    }
    assert by_name["stock_after_undo"]["value"]["atta"] == 200


def test_a_missing_credit_flag_fails_the_run() -> None:
    checks = run(FakeGateway(credit_flag=False))
    by_name = results(checks)
    assert not by_name["credit_flagged"]["ok"]
    assert not all(check["ok"] for check in checks)


def test_without_a_stock_probe_those_checks_are_reported_not_measured() -> None:
    gateway = FakeGateway()

    async def owner(approval_id: str) -> None:
        await gateway.owner_taps()

    checks = asyncio.run(golden.run(gateway, owner, None))
    by_name = results(checks)
    assert by_name["stock_after_commit"] == {
        "check": "stock_after_commit",
        "ok": None,
        "value": "not measured",
    }
    assert all(check["ok"] is not False for check in checks)
