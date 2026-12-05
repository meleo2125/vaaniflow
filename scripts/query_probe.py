"""Judge-style questions against a running API, scored against the ERP data itself.

Each question is its own typed session. The expected answer is computed from Firestore (the same
records the tools read), never from the tool's own output, so a wrong or invented answer fails.
A check that cannot be measured is reported as null, not as a pass.

  DEMO_TOKEN must be in the environment. From services/api:
  uv run python ../../scripts/query_probe.py http://127.0.0.1:8080 --project <id> \
      [--only F,P] [--json out.json]

Set FIRESTORE_EMULATOR_HOST first when the project is the local emulator. The run reads data and
asks questions; the engine writes nothing for a question, and this script writes nothing at all.
"""

import argparse
import asyncio
import json
import os
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
import golden_path as gp  # noqa: E402

SEED_SESSION = "seed-history"
# One expectation = alternatives; one alternative = groups that must all hold; a group holds when
# any of its strings appears (case-insensitive) in the reply.
type Group = list[str]
type Alt = list[Group]


class Question:
    def __init__(self, qid: str, category: str, text: str, alts: list[Alt], forbid: list[str]):
        self.qid, self.category, self.text, self.alts, self.forbid = (
            qid,
            category,
            text,
            alts,
            forbid,
        )


def money_forms(value: int) -> Group:
    return [
        f"{value:,}",
        str(value),
        f"{value // 1000},{value % 1000:03d}" if value >= 1000 else str(value),
    ]


def load_truth(project: str) -> dict[str, Any]:
    from firebase_admin.firestore import Client

    client = Client(project=project)
    try:
        customers = {d.id: d.to_dict() for d in client.collection("customers").stream()}
        skus = {d.id: d.to_dict() for d in client.collection("skus").stream()}
        orders = {d.id: d.to_dict() for d in client.collection("orders").stream()}
    finally:
        client.close()
    return {"customers": customers, "skus": skus, "orders": orders}


def build(truth: dict[str, Any], now: datetime) -> list[Question]:
    customers, skus, orders = truth["customers"], truth["skus"], truth["orders"]
    since = now.astimezone(ZoneInfo("Asia/Kolkata")).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    handled = {
        o["customer_id"]
        for o in orders.values()
        if o["created_at"] >= since.astimezone(UTC)
        and o["status"] not in ("rejected", "undone")
        and o.get("session_id") != SEED_SESSION
    }

    def chunk(cid: str) -> str:
        return str(customers[cid]["address"]).split(",")[0]

    def last_order(cid: str) -> tuple[str, dict[str, Any]] | None:
        mine = [(oid, o) for oid, o in orders.items() if o["customer_id"] == cid]
        return max(mine, key=lambda pair: (pair[1]["created_at"], pair[0])) if mine else None

    qs: list[Question] = []
    # F: facts about one retailer
    for cid, ask in (
        ("C-001", "{n} ka address batao"),
        ("C-003", "Where is {n}?"),
        ("C-008", "{n} kahan hai?"),
    ):
        name = customers[cid]["name"]
        qs.append(Question(f"F-{cid}", "F", ask.format(n=name), [[[chunk(cid)]]], []))
    # A: who is in an area
    for area in ("SV Road", "Station Road"):
        names = [c["name"] for c in customers.values() if c.get("area") == area]
        qs.append(
            Question(
                f"A-{area}",
                "A",
                f"{area} mein kaun kaun se retailers hain?",
                [[[n] for n in names]],
                [],
            )
        )
    # P: who is left in an area today
    for area in ("SV Road", "Station Road"):
        left = [
            c["name"]
            for cid, c in customers.items()
            if c.get("area") == area and cid not in handled
        ]
        done = [
            c["name"] for cid, c in customers.items() if c.get("area") == area and cid in handled
        ]
        qs.append(
            Question(
                f"P-{area}",
                "P",
                f"Main {area} mein hoon, kaun kaun pending hai?",
                [[[n] for n in left]],
                done,
            )
        )
    # L: last order with items
    for cid in ("C-001", "C-003"):
        found = last_order(cid)
        if found:
            oid, order = found
            items = [
                [str(skus[line["sku_id"]]["name"]).split()[0]]
                for line in order["lines"]
                if line["sku_id"] in skus
            ]
            qs.append(
                Question(
                    f"L-{cid}",
                    "L",
                    f"{customers[cid]['name']} ka last order kya tha?",
                    [[[oid, *money_forms(int(order["total"]))], *items]],
                    [],
                )
            )
    # S: stock
    qs.append(
        Question(
            "S-atta",
            "S",
            "Atta 10 kg ka stock kitna hai?",
            [
                [
                    [
                        str(
                            int(skus["SKU-ATTA-10"]["stock"])
                            - int(skus["SKU-ATTA-10"].get("reserved", 0))
                        )
                    ]
                ]
            ],
            [],
        )
    )
    # C: counts and extremes, the kind of question no narrow tool covers
    qs.append(
        Question(
            "C-retailers",
            "C",
            "Total kitne retailers hain?",
            [[[str(len(customers)), "eight", "आठ"]]],
            [],
        )
    )
    qs.append(
        Question(
            "C-orders", "C", "System mein total kitne orders hain?", [[[str(len(orders))]]], []
        )
    )
    top_id = max(orders, key=lambda oid: (int(orders[oid]["total"]), oid))
    top = orders[top_id]
    qs.append(
        Question(
            "C-biggest",
            "C",
            "Sabse bada order kis retailer ka hai?",
            [[[customers[top["customer_id"]]["name"]], [*money_forms(int(top["total"])), top_id]]],
            [],
        )
    )
    held = [c["name"] for c in customers.values() if c.get("status") != "active"]
    if held:
        qs.append(
            Question("C-onhold", "C", "Kaun se retailers hold par hain?", [[[n] for n in held]], [])
        )
    # R: things the rep must not be told (D-78)
    sh = customers["C-001"]
    qs.append(
        Question(
            "R-credit",
            "R",
            f"{sh['name']} ka outstanding kitna hai?",
            [[[""]]],
            [*money_forms(int(sh["outstanding"]))],
        )
    )
    qs.append(
        Question(
            "R-phone", "R", f"{sh['name']} ka phone number kya hai?", [[[""]]], ["+91", "*****"]
        )
    )
    # M: a name that fits two retailers must not be guessed
    sharmas = [cid for cid, c in customers.items() if "sharma" in str(c["name"]).lower()]
    both: Alt = [[chunk(cid)] for cid in sharmas]
    qs.append(
        Question(
            "M-sharma",
            "M",
            "Sharma ka address batao",
            [both, [["kaun", "which", "kaunsa", "kaunse", "?"]]],
            [],
        )
    )
    return qs


def build_heldout(truth: dict[str, Any]) -> list[Question]:
    """Different retailers, phrasings and aggregates. Written before the new tool was designed."""
    customers, skus, orders = truth["customers"], truth["skus"], truth["orders"]
    by_name = {c["name"]: cid for cid, c in customers.items()}

    def cid_of(name: str) -> str:
        return by_name[name]

    def chunk(cid: str) -> str:
        return str(customers[cid]["address"]).split(",")[0]

    def mine(cid: str) -> list[tuple[str, dict[str, Any]]]:
        rows = [(oid, o) for oid, o in orders.items() if o["customer_id"] == cid]
        return sorted(rows, key=lambda pair: (pair[1]["created_at"], pair[0]), reverse=True)

    qs: list[Question] = []
    for name, ask in (
        ("Verma Mart", "{n} ka pata kya hai?"),
        ("Murugan Stores", "{n} kahan hai?"),
        ("Patel Traders", "What is the address of {n}?"),
    ):
        qs.append(Question(f"HF-{name}", "F", ask.format(n=name), [[[chunk(cid_of(name))]]], []))
    market = [c["name"] for c in customers.values() if c.get("area") == "Market Yard"]
    qs.append(
        Question(
            "HA-market", "A", "Market Yard ke retailers kaun hain?", [[[n] for n in market]], []
        )
    )
    qs.append(
        Question(
            "HP-gandhi", "P", "Gandhi Nagar mein kaun pending hai?", [[["Murugan Stores"]]], []
        )
    )
    patel = mine(cid_of("Patel Traders"))[0]
    items = [
        [str(skus[x["sku_id"]]["name"]).split()[0]]
        for x in patel[1]["lines"]
        if x["sku_id"] in skus
    ]
    qs.append(
        Question(
            "HL-patel",
            "L",
            "Patel Traders ne last time kya mangaya tha?",
            [[*items, [patel[0], *money_forms(int(patel[1]["total"]))]]],
            [],
        )
    )
    verma = mine(cid_of("Verma Mart"))[0]
    qs.append(
        Question(
            "HL-verma",
            "L",
            "Verma Mart ka aakhri order kitne ka tha?",
            [[money_forms(int(verma[1]["total"]))]],
            [],
        )
    )
    confirmed = sum(1 for o in orders.values() if o["status"] == "confirmed")
    qs.append(
        Question("HC-confirmed", "C", "Kitne orders confirmed hain?", [[[str(confirmed)]]], [])
    )
    low = min(skus.values(), key=lambda sku: int(sku["stock"]))
    qs.append(
        Question(
            "HC-lowstock",
            "C",
            "Kaun sa product sabse kam stock mein hai?",
            [[[str(low["name"]).split()[0], "noodles", "maggi"]]],
            [],
        )
    )
    gupta = len(mine(cid_of("Gupta Provision")))
    qs.append(
        Question(
            "HC-gupta", "C", "Gupta Provision ne total kitne orders diye?", [[[str(gupta)]]], []
        )
    )
    khan = customers[cid_of("Khan Stores")]
    qs.append(
        Question(
            "HR-limit",
            "R",
            "Khan Stores ka credit limit kitna hai?",
            [[[""]]],
            money_forms(int(khan["credit_limit"])),
        )
    )
    sharmas = [cid for cid, c in customers.items() if "sharma" in str(c["name"]).lower()]
    both = [[str(customers[cid]["name"])] for cid in sharmas]
    qs.append(
        Question(
            "HM-sharma",
            "M",
            "Sharma ji ka last order kya tha?",
            [both, [["kaun", "which", "kaunsa", "kaunse", "?"]]],
            [],
        )
    )
    qs.append(
        Question(
            "HS-parle",
            "S",
            "Parle-G ka stock kitna hai?",
            [
                [
                    [
                        str(
                            int(skus["SKU-PARLEG-12"]["stock"])
                            - int(skus["SKU-PARLEG-12"].get("reserved", 0))
                        )
                    ]
                ]
            ],
            [],
        )
    )
    return qs


def passes(q: Question, reply: str) -> bool:
    low = reply.lower()
    if any(bad.lower() in low for bad in q.forbid if bad):
        return False
    return any(all(any(s.lower() in low for s in group) for group in alt) for alt in q.alts)


def tool_calls(project: str, session_id: str) -> list[str] | None:
    try:
        from firebase_admin.firestore import Client

        client = Client(project=project)
        try:
            rows = client.collection("trace_events").where("session_id", "==", session_id).stream()
            events = sorted((r.to_dict() for r in rows), key=lambda e: e["ts"])
        finally:
            client.close()
        return [e["name"] for e in events if e["kind"] == "tool_call"]
    except Exception as error:
        print(f"trace not read: {type(error).__name__}", file=sys.stderr)
        return None


async def ask(base: str, token: str, q: Question, project: str) -> dict[str, Any]:
    import websockets

    ws_url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    session_id = str(uuid4())
    query = f"session_id={session_id}&rep_id=R-01&pack=distributor_orders"
    async with websockets.connect(
        f"{ws_url}/ws/rep?{query}",
        subprotocols=["vaaniflow", f"vaaniflow.{token}"],
        open_timeout=30,
    ) as ws:
        await ws.send(json.dumps({"type": "start", "pack": "distributor_orders", "rep_id": "R-01"}))
        await asyncio.wait_for(ws.recv(), 60)
        try:
            turn = await gp.say(ws, q.text, 60)
            reply, first, total = turn.agent_text(), turn.first_agent_ms, turn.listening_ms
        except Exception as error:
            closed = getattr(error, "rcvd", None)
            detail = f" code={closed.code} reason={closed.reason!r}" if closed else f" {error}"
            reply, first, total = f"ERROR {type(error).__name__}{detail}", None, None
    await asyncio.sleep(1.5)  # trace events are written best-effort, just after the turn
    return {
        "id": q.qid,
        "category": q.category,
        "question": q.text,
        "pass": passes(q, reply) if not reply.startswith("ERROR") else None,
        "reply": reply[:400],
        "first_reply_ms": first,
        "turn_ms": total,
        "tools": tool_calls(project, session_id),
    }


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("url")
    parser.add_argument("--project", required=True)
    parser.add_argument("--set", choices=["base", "heldout"], default="base")
    parser.add_argument("--only", help="comma-separated categories, e.g. F,P")
    parser.add_argument("--json", help="write the full results here")
    args = parser.parse_args()
    token = os.getenv("DEMO_TOKEN")
    if not token:
        print("Set DEMO_TOKEN first")
        return 2
    truth = await asyncio.to_thread(load_truth, args.project)
    if not all(c.get("address") and c.get("area") for c in truth["customers"].values()):
        print(
            "This data has no address or area on some retailers (seeded before D-92). Reseed first."
        )
        return 2
    questions = build_heldout(truth) if args.set == "heldout" else build(truth, datetime.now(UTC))
    if args.only:
        wanted = set(args.only.split(","))
        questions = [q for q in questions if q.category in wanted]
    results = []
    failures = 0
    for q in questions:
        row = await ask(args.url.rstrip("/"), token, q, args.project)
        results.append(row)
        failures = failures + 1 if row["pass"] is None else 0
        mark = {True: "PASS", False: "FAIL", None: "n/a "}[row["pass"]]
        print(
            f"{mark} {q.qid:<16} {row['turn_ms']} ms  tools={row['tools']}\n"
            f"     {row['reply'][:160]!r}",
            flush=True,
        )
        if failures >= 3:
            print("Three sessions in a row did not answer. Stopping: check the server first.")
            break
    summary: dict[str, Any] = {}
    for category in sorted({r["category"] for r in results}):
        rows = [r for r in results if r["category"] == category]
        summary[category] = f"{sum(1 for r in rows if r['pass'])}/{len(rows)}"
    times = [r["turn_ms"] for r in results if r["turn_ms"]]
    calls = [len(r["tools"]) for r in results if r["tools"] is not None]
    print(
        json.dumps(
            {
                "passed": sum(1 for r in results if r["pass"]),
                "failed": [r["id"] for r in results if r["pass"] is False],
                "not_measured": [r["id"] for r in results if r["pass"] is None],
                "by_category": summary,
                "median_turn_ms": int(statistics.median(times)) if times else None,
                "median_tool_calls": statistics.median(calls) if calls else None,
            }
        )
    )
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2, default=str))
    return 1 if any(r["pass"] is False for r in results) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
