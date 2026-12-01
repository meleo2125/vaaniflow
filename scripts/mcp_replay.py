"""Typed replay of the phone failures from 1 Dec 2026, against a running API (ORDER_TOOL=mcp).

Each scenario is its own session. Every check is measured from the gateway's events. A check that
cannot be measured is reported as null. Orders it confirms are undone at the end of the scenario.

  DEMO_TOKEN must be in the environment. From services/api:
  uv run python ../../scripts/mcp_replay.py http://127.0.0.1:8080 [--verbose]

Scenarios (the phone traces they come from):
  soaps      "5 cases of soaps": a plural once scored 0.0 and no read-back was made.
  kg_to_bags "25 kilo", then "5 kilo wale": it worked out 5 bags, then kept asking.
  questions  "what other retailers do we have" / "kitna atta bacha hai": answered, draft untouched.
"""

import argparse
import asyncio
import json
import os
import sys
from typing import Any
from uuid import uuid4

sys.path.insert(0, os.path.dirname(__file__))
import golden_path as gp  # noqa: E402

RETAILERS = ("Sharma", "Gupta", "Verma", "Khan", "Murugan", "Patel", "Joshi")


def lines(turn: gp.Turn) -> dict[str, int]:
    return gp.lines_of(turn)


def total(turn: gp.Turn) -> int | None:
    return ((turn.last("draft.update") or {}).get("draft") or {}).get("total")


def asked(turn: gp.Turn) -> bool:
    return gp.READBACK in turn.agent_text()


def order_events(turn: gp.Turn, status: str) -> list[dict]:
    return [e for e in turn.all("order.update") if e.get("status") == status]


async def session(base: str, token: str, name: str, script: Any, timeout: float) -> list[dict]:
    import websockets

    ws_url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    query = f"session_id={uuid4()}&rep_id=R-01&pack=distributor_orders"
    async with websockets.connect(
        f"{ws_url}/ws/rep?{query}",
        subprotocols=["vaaniflow", f"vaaniflow.{token}"],
        open_timeout=30,
    ) as ws:
        await ws.send(json.dumps({"type": "start", "pack": "distributor_orders", "rep_id": "R-01"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout))
        out = [gp.check(f"{name}: session_ready", ready.get("type") == "session.ready", None)]
        try:
            out += await script(ws, name, timeout)
        except Exception as error:
            out.append(gp.check(f"{name}: ran", False, f"{type(error).__name__}: {error}"[:200]))
        return out


async def soaps(ws: Any, name: str, timeout: float) -> list[dict]:
    first = await gp.say(ws, "Verma ji ke liye 5 cases of soaps", timeout)
    yes = await gp.say(ws, "haan", timeout)
    undo = await gp.say(ws, "wapas karo", timeout)
    return [
        gp.check(
            f"{name}: draft",
            lines(first) == {"SKU-SOAP-4": 5} and total(first) == 4800,
            lines(first),
        ),
        gp.check(f"{name}: read back on the first turn", asked(first), first.agent_text()[:160]),
        gp.check(
            f"{name}: yes confirms", bool(order_events(yes, "confirmed")), yes.agent_text()[:160]
        ),
        gp.check(f"{name}: undo", bool(order_events(undo, "undone")), undo.agent_text()[:160]),
    ]


async def kg_to_bags(ws: Any, name: str, timeout: float) -> list[dict]:
    first = await gp.say(ws, "25 kilo atta for Verma ji", timeout)
    second = await gp.say(ws, "5 kilo wale", timeout)
    results = [
        gp.check(f"{name}: first reply", True, first.agent_text()[:200]),
        gp.check(
            f"{name}: 5 bags of 5 kg, read back",
            lines(second) == {"SKU-ATTA-5": 5} and total(second) == 1100 and asked(second),
            {"lines": lines(second), "total": total(second), "reply": second.agent_text()[:160]},
        ),
    ]
    if asked(first) and not asked(second):
        results.append(gp.check(f"{name}: read back by turn 2", False, None))
    yes = await gp.say(ws, "haan", timeout)
    undo = await gp.say(ws, "wapas karo", timeout)
    results += [
        gp.check(
            f"{name}: yes confirms", bool(order_events(yes, "confirmed")), yes.agent_text()[:160]
        ),
        gp.check(f"{name}: undo", bool(order_events(undo, "undone")), undo.agent_text()[:160]),
    ]
    return results


async def questions(ws: Any, name: str, timeout: float) -> list[dict]:
    who = await gp.say(ws, "what other retailers do we have", timeout)
    stock = await gp.say(ws, "kitna atta bacha hai", timeout)
    named = [r for r in RETAILERS if r.lower() in who.agent_text().lower()]
    return [
        gp.check(
            f"{name}: retailers named",
            len(named) >= 2,
            {"named": named, "reply": who.agent_text()[:200]},
        ),
        gp.check(f"{name}: no draft opened", not who.all("draft.update"), None),
        gp.check(
            f"{name}: stock answered with a number",
            any(c.isdigit() for c in stock.agent_text()) and not stock.all("draft.update"),
            stock.agent_text()[:200],
        ),
    ]


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("url")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    gp.VERBOSE = args.verbose
    token = os.getenv("DEMO_TOKEN")
    if not token:
        print("Set DEMO_TOKEN first")
        return 2
    base = args.url.rstrip("/")
    checks: list[dict] = []
    for name, script in (("soaps", soaps), ("kg_to_bags", kg_to_bags), ("questions", questions)):
        checks += await session(base, token, name, script, 60)
    for item in checks:
        print(json.dumps(item))
    failed = [c["check"] for c in checks if c["ok"] is False]
    print(json.dumps({"passed": not failed, "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
