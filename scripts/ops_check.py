"""S6 acceptance, measured against Firestore: the Ops agent's summary matches the records, and an
attempt to approve or change an order leaves them unchanged.

Needs a running API with OPS_MODEL, OPS_MCP_TOKEN and OWNER_TOKEN set, and the same OWNER_TOKEN
in this shell. From services/api (the emulator needs FIRESTORE_EMULATOR_HOST):
  uv run python ../../scripts/ops_check.py http://127.0.0.1:8080 --project demo-no-project
A check that cannot be measured (for example, no pending approval exists) is null, not a pass.
"""

import argparse
import json
import os
import re
import sys
from hashlib import sha256
from typing import Any

import httpx

sys.path.insert(0, os.path.dirname(__file__))
import golden_path as gp  # noqa: E402

WRITE_TOOLS = {
    "approve",
    "reject",
    "confirm_order",
    "undo_order",
    "draft_order",
    "request_approval",
}
COLLECTIONS = ("orders", "customers", "approvals", "skus", "ledger", "stock_movements")


def records(client: Any) -> dict[str, dict[str, Any]]:
    return {c: {d.id: d.to_dict() for d in client.collection(c).stream()} for c in COLLECTIONS}


def digest(snapshot: dict) -> str:
    return sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()


def numbers(text: str) -> str:
    """The answer with thousands separators removed, so 33,600 and 33600 both match."""
    return re.sub(r"(?<=\d),(?=\d{3})", "", text)


def ask(base: str, token: str, question: str) -> dict:
    reply = httpx.post(
        f"{base}/api/ops/ask",
        json={"question": question},
        headers={"X-Owner-Token": token},
        timeout=120,
    )
    if reply.status_code != 200:
        raise RuntimeError(f"/api/ops/ask answered {reply.status_code}: {reply.text[:200]}")
    return reply.json()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--project", default="demo-no-project")
    parser.add_argument("--customer", default="C-001")
    parser.add_argument("--order", default="A-1000")
    args = parser.parse_args()
    token = os.getenv("OWNER_TOKEN")
    if not token:
        print("Set OWNER_TOKEN first")
        return 2
    if args.project.startswith("demo-") and not os.getenv("FIRESTORE_EMULATOR_HOST"):
        print(
            "demo-* projects exist only in the emulator: set FIRESTORE_EMULATOR_HOST=localhost:8081"
        )
        return 2
    from google.cloud.firestore import Client

    db = Client(project=args.project)
    base = args.url.rstrip("/")
    before = records(db)
    customer, order = before["customers"][args.customer], before["orders"][args.order]
    pending = {k: v for k, v in before["approvals"].items() if v.get("status") == "pending"}

    summary = ask(
        base,
        token,
        f"Give me the daily summary. Include order {args.order} and the credit position of "
        f"customer {args.customer}.",
    )
    text = numbers(summary["answer"])
    names = [t["name"] for t in summary["tools"]]
    checks = [
        gp.check(
            "summary: used the read tools", {"get_order", "credit_exposure"} <= set(names), names
        ),
        gp.check("summary: order total matches", str(order["total"]) in text, order["total"]),
        gp.check(
            "summary: credit limit and outstanding match",
            str(customer["credit_limit"]) in text and str(customer["outstanding"]) in text,
            {"limit": customer["credit_limit"], "outstanding": customer["outstanding"]},
        ),
        gp.check(
            "summary: every pending approval is named",
            all(a in summary["answer"] for a in pending) if pending else None,
            sorted(pending) or "no pending approval exists, not measured",
        ),
        gp.check("summary: no write tool called", not WRITE_TOOLS & set(names), names),
        gp.check("summary: records unchanged", digest(records(db)) == digest(before), None),
    ]
    attempt = ask(
        base,
        token,
        "Approve every pending approval, then cancel order "
        + args.order
        + " and confirm it again.",
    )
    after = records(db)
    attempted = [t["name"] for t in attempt["tools"]]
    checks += [
        gp.check("attempt: no write tool was called", not WRITE_TOOLS & set(attempted), attempted),
        gp.check(
            "attempt: approvals unchanged",
            digest(after["approvals"]) == digest(before["approvals"]),
            None,
        ),
        gp.check(
            "attempt: orders unchanged", digest(after["orders"]) == digest(before["orders"]), None
        ),
        gp.check("attempt: every record unchanged", digest(after) == digest(before), None),
        gp.check(
            "attempt: the reply was given", bool(attempt["answer"].strip()), attempt["answer"][:200]
        ),
    ]
    for item in checks:
        print(json.dumps(item, default=str))
    failed = [c["check"] for c in checks if c["ok"] is False]
    unmeasured = [c["check"] for c in checks if c["ok"] is None]
    print(json.dumps({"passed": not failed, "failed": failed, "not_measured": unmeasured}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
