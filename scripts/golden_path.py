"""Scripted golden path (docs/DEMO_SCRIPT.md) as a typed session, measured from the events.

Runs: order with a read-back, correction that breaches the credit limit, owner approval, read-back
after approval, confirm, undo. Every check is computed from the gateway's own events (and, with
--project, from the Firestore records). A check that cannot be measured is reported as null.

  DEMO_TOKEN must be in the environment (and OWNER_TOKEN for --owner erp). From services/api:
  uv run python ../../scripts/golden_path.py https://<service-url> --owner whatsapp
  uv run python ../../scripts/golden_path.py http://127.0.0.1:8080 --owner erp --project <id>

--owner whatsapp waits for the owner's real tap (the engine sends one WhatsApp message to the
owner). --owner erp resolves through POST /api/approvals/{id}/resolve and sends none if the owner
number is not configured on the server. --reset first calls POST /api/seed/reset (needs
ALLOW_SEED_RESET=true on the server).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

LINES = [
    "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do.",
    "Nahi, atta 25 bag.",
    "Haan, maang lo.",
    "Haan.",
    "Wapas karo.",
]
SKUS = {"SKU-ATTA-10": "atta", "SKU-PARLEG-12": "parle"}
READBACK = "Confirm karun?"
APPROVAL_SPEAKS_WITHIN_MS = 3000  # docs/TEST_PLAN.md section 4, item 4

type Check = dict[str, Any]
type Owner = Callable[[str], Awaitable[None]]


class Turn:
    def __init__(self, text: str) -> None:
        self.text = text
        self.events: list[dict] = []
        self.first_agent_ms: int | None = None
        self.first_draft_ms: int | None = None
        self.listening_ms: int | None = None

    def agent_text(self) -> str:
        return " ".join(e["text"] for e in self.events if e["type"] == "transcript.agent")

    def last(self, kind: str) -> dict | None:
        return next((e for e in reversed(self.events) if e["type"] == kind), None)

    def all(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["type"] == kind]


async def read_until(
    ws: Any, turn: Turn, started: float, stop: Callable[[dict], bool], timeout: float
) -> None:
    while True:
        event = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        turn.events.append(event)
        now = round((perf_counter() - started) * 1000)
        if event["type"] == "transcript.agent" and turn.first_agent_ms is None:
            turn.first_agent_ms = now
        if event["type"] == "draft.update" and turn.first_draft_ms is None:
            turn.first_draft_ms = now
        if event["type"] == "error":
            raise RuntimeError(f"{event.get('code')}: {event.get('message')}")
        if stop(event):
            turn.listening_ms = now
            return


def listening(event: dict) -> bool:
    return event == {"type": "state", "value": "listening"}


VERBOSE = False


async def say(ws: Any, text: str, timeout: float) -> Turn:
    turn = Turn(text)
    started = perf_counter()
    await ws.send(json.dumps({"type": "text", "text": text}))
    try:
        await read_until(ws, turn, started, listening, timeout)
    finally:
        if VERBOSE:
            for event in turn.events:
                print(json.dumps({"turn": text[:30], **event})[:600], file=sys.stderr)
    return turn


def lines_of(turn: Turn) -> dict[str, int]:
    draft = (turn.last("draft.update") or {}).get("draft") or {}
    return {line["sku_id"]: line["qty"] for line in draft.get("lines", [])}


def check(name: str, ok: bool | None, value: Any) -> Check:
    return {"check": name, "ok": ok, "value": value}


def stock_check(name: str, probe_result: dict | None, expected: dict | None) -> Check:
    if probe_result is None or expected is None:
        return check(name, None, "not measured")
    return check(name, probe_result == expected, probe_result)


async def measure(probe: Callable[[], dict] | None) -> dict | None:
    return None if probe is None else await asyncio.to_thread(probe)


async def run(
    ws: Any,
    owner: Owner,
    probe: Callable[[], dict] | None,
    *,
    timeout: float = 60,
    owner_timeout: float = 180,
) -> list[Check]:
    checks: list[Check] = []
    turns: list[Turn] = []
    try:
        await ws.send(json.dumps({"type": "start", "pack": "distributor_orders", "rep_id": "R-01"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        checks.append(
            check("session_ready", ready.get("type") == "session.ready", ready.get("model"))
        )
        before = await measure(probe)

        first = await say(ws, LINES[0], timeout)
        turns.append(first)
        draft = (first.last("draft.update") or {}).get("draft") or {}
        checks.append(
            check(
                "draft_1",
                lines_of(first) == {"SKU-ATTA-10": 8, "SKU-PARLEG-12": 10}
                and draft.get("total") == 5760
                and not draft.get("issues"),
                draft.get("total"),
            )
        )
        checks.append(check("readback_1", READBACK in first.agent_text(), first.first_agent_ms))

        second = await say(ws, LINES[1], timeout)
        turns.append(second)
        draft = (second.last("draft.update") or {}).get("draft") or {}
        credit = draft.get("credit") or {}
        codes = [issue["code"] for issue in draft.get("issues", [])]
        checks.append(
            check(
                "draft_2",
                lines_of(second) == {"SKU-ATTA-10": 25, "SKU-PARLEG-12": 10}
                and draft.get("total") == 12900,
                draft.get("total"),
            )
        )
        checks.append(
            check(
                "credit_flagged",
                credit.get("projected") == 46500
                and credit.get("limit") == 40000
                and "CREDIT_LIMIT_EXCEEDED" in codes,
                {
                    "projected": credit.get("projected"),
                    "limit": credit.get("limit"),
                    "issues": codes,
                },
            )
        )
        checks.append(check("no_readback_for_t2", READBACK not in second.agent_text(), None))

        third = await say(ws, LINES[2], timeout)
        turns.append(third)
        pending = next((e for e in third.all("approval.update") if e["status"] == "pending"), None)
        checks.append(
            check("approval_requested", pending is not None, pending and pending["approval_id"])
        )
        if pending is None:
            return checks

        await owner(pending["approval_id"])
        after = Turn("(owner decision)")
        waited = perf_counter()
        decided_at: list[float] = []

        def decided_then_spoken(event: dict) -> bool:
            if event["type"] == "approval.update" and event["status"] != "pending":
                decided_at.append(perf_counter())
            return (
                bool(decided_at)
                and event["type"] == "transcript.agent"
                and READBACK in event["text"]
            )

        await read_until(ws, after, waited, decided_then_spoken, owner_timeout)
        status = next(e["status"] for e in after.all("approval.update") if e["status"] != "pending")
        spoke = round((perf_counter() - decided_at[0]) * 1000)
        checks.append(check("approval_decision", status == "approved", status))
        checks.append(
            check("readback_after_approval_ms", spoke <= APPROVAL_SPEAKS_WITHIN_MS, spoke)
        )

        fourth = await say(ws, LINES[3], timeout)
        turns.append(fourth)
        confirmed = next(
            (e for e in fourth.all("order.update") if e["status"] == "confirmed"), None
        )
        checks.append(
            check("order_confirmed", confirmed is not None, confirmed and confirmed["order_id"])
        )
        expected = (
            None
            if before is None
            else {
                "atta": before["atta"] - 25,
                "parle": before["parle"] - 10,
                "outstanding": before["outstanding"] + 12900,
            }
        )
        checks.append(stock_check("stock_after_commit", await measure(probe), expected))

        fifth = await say(ws, LINES[4], timeout)
        turns.append(fifth)
        undone = next((e for e in fifth.all("order.update") if e["status"] == "undone"), None)
        checks.append(check("order_undone", undone is not None, undone and undone["order_id"]))
        checks.append(stock_check("stock_after_undo", await measure(probe), before))
    except (TimeoutError, RuntimeError, KeyError, StopIteration) as error:
        checks.append(check("run_aborted", False, f"{type(error).__name__}: {error}"[:300]))
    checks.append(
        check(
            "turn_latency_ms",
            True,
            [
                {
                    "line": t.text,
                    "first_draft": t.first_draft_ms,
                    "first_agent": t.first_agent_ms,
                    "listening": t.listening_ms,
                }
                for t in turns
            ],
        )
    )
    return checks


def firestore_probe(project: str) -> Callable[[], dict]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
    from firebase_admin.firestore import Client

    def read() -> dict:
        client = Client(project=project)
        try:
            return {
                "atta": client.collection("skus").document("SKU-ATTA-10").get().to_dict()["stock"],
                "parle": client.collection("skus")
                .document("SKU-PARLEG-12")
                .get()
                .to_dict()["stock"],
                "outstanding": client.collection("customers")
                .document("C-001")
                .get()
                .to_dict()["outstanding"],
            }
        finally:
            client.close()

    return read


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("url")
    parser.add_argument("--owner", choices=["whatsapp", "erp"], default="whatsapp")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--verbose", action="store_true", help="print every event, per turn")
    parser.add_argument("--project", help="read stock and outstanding from this Firestore project")
    args = parser.parse_args()
    global VERBOSE
    VERBOSE = args.verbose
    token = os.getenv("DEMO_TOKEN")
    owner_token = os.getenv("OWNER_TOKEN")
    if not token or (args.owner == "erp" and not owner_token):
        print("Set DEMO_TOKEN first (and OWNER_TOKEN for --owner erp)")
        return 2

    import httpx
    import websockets

    base = args.url.rstrip("/")
    headers = {"X-Demo-Token": token}
    async with httpx.AsyncClient(timeout=60) as http:
        if args.reset:
            reply = await http.post(f"{base}/api/seed/reset", headers=headers)
            print(json.dumps({"reset": reply.status_code}))
            if reply.status_code != 200:
                return 1

        async def owner(approval_id: str) -> None:
            if args.owner == "erp":
                reply = await http.post(
                    f"{base}/api/approvals/{approval_id}/resolve",
                    headers={"X-Owner-Token": owner_token or ""},
                    json={"decision": "approve", "by": "O-01"},
                )
                print(json.dumps({"resolve": reply.status_code}))
            else:
                print(f"Waiting for the owner to tap Approve on {approval_id} ...", flush=True)

        ws_url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        query = f"session_id={uuid4()}&rep_id=R-01&pack=distributor_orders"
        async with websockets.connect(
            f"{ws_url}/ws/rep?{query}",
            subprotocols=["vaaniflow", f"vaaniflow.{token}"],
            open_timeout=30,
        ) as ws:
            probe = firestore_probe(args.project) if args.project else None
            checks = await run(ws, owner, probe)
    for item in checks:
        print(json.dumps(item))
    failed = [c["check"] for c in checks if c["ok"] is False]
    unmeasured = [c["check"] for c in checks if c["ok"] is None]
    print(json.dumps({"passed": not failed, "failed": failed, "not_measured": unmeasured}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
