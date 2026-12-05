"""Owner approval for T2 orders: request, resolve, supersede and expire.

An approval reserves stock and creates the order as `pending_approval`. Only the engine's
Firestore transactions here and in `commit.py` change these records.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Literal

from firebase_admin.firestore import Client, Transaction, transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from app.engine.catalog import Customer, Sku
from app.engine.commit import commit_approved
from app.engine.policy import OrderPolicy, highest_tier
from app.engine.trace import TraceSink, best_effort, emit
from app.packs import load_pack
from app.tool_models import ApprovalReason, ValidationIssue

if TYPE_CHECKING:
    from app.engine.drafts import Draft

Decision = Literal["approve", "reject"]
logger = logging.getLogger(__name__)

# Doc IDs: AP-0007 is the first approval of the demo script; real SP2 taps used AP-0001..AP-0010
# on another project, so the demo counter starts here.
FIRST_APPROVAL_NUMBER = 7
FIRST_ORDER_NUMBER = 1042
TIMEOUT = timedelta(minutes=load_pack("distributor_orders").approval.timeout_minutes)

_OWNER_REASONS = {
    "CREDIT_LIMIT_EXCEEDED": "credit limit exceeded",
    "ORDER_VALUE_HIGH": "high order value",
    "QTY_ANOMALY": "unusual quantity",
}


def owner_approval_reason(reason: ApprovalReason, issues: Iterable[ValidationIssue]) -> str:
    """Get owner-facing text from the reason code and trusted validation issues."""
    codes = {issue.code for issue in issues}
    label = _OWNER_REASONS[reason]
    if "DUPLICATE_SUSPECTED" not in codes:
        return label
    if reason == "QTY_ANOMALY" and reason not in codes:
        return "possible duplicate"
    return f"{label} and a possible duplicate"


# Tests replace this to capture trace events; None means the Firestore trace writer.
trace_sink: TraceSink | None = None


def _trace(session_id: object, approval_id: str, status: str, via: str) -> None:
    if isinstance(session_id, str):
        sink = best_effort(trace_sink or emit)
        sink(
            session_id,
            "human_gate",
            "human",
            "approval_resolved",
            "gate" if status == "approved" else "warn",
            0,
            {"approval_id": approval_id, "status": status, "via": via},
        )


# --- listeners: a session hears about its own approvals -------------------------------------
_listeners: dict[str, Callable[[dict[str, object]], None]] = {}
_lock = threading.Lock()


def listen(approval_id: str, callback: Callable[[dict[str, object]], None]) -> None:
    with _lock:
        _listeners[approval_id] = callback


def unlisten(approval_id: str) -> None:
    with _lock:
        _listeners.pop(approval_id, None)


def _notify(event: dict[str, object]) -> None:
    with _lock:
        callback = _listeners.get(str(event["approval_id"]))
    if callback is not None:
        try:
            callback(event)
        except Exception as error:
            logger.warning("Approval listener failed (%s)", type(error).__name__)


# --- Firestore client for the webhook --------------------------------------------------------
_client: Client | None = None


def _shared_client() -> Client:
    global _client
    if _client is None:
        _client = Client(project=os.getenv("GCP_PROJECT_ID") or "demo-no-project")
    return _client


def get_approval(client: Client, approval_id: str) -> dict | None:
    return client.collection("approvals").document(approval_id).get().to_dict()


# --- request ---------------------------------------------------------------------------------
def approval_key(order_key: str) -> str:
    return f"{order_key}:approval"


def request_approval(
    client: Client,
    draft: Draft,
    policy: OrderPolicy,
    *,
    session_id: str,
    rep_id: str,
    reason: ApprovalReason,
    now: datetime,
    order_key: str,
    language: str = "en",
) -> tuple[str, str | None, str | None]:
    """Return (code, approval_id, order_id). Codes: OK, IDEMPOTENT_REPLAY or a failure."""
    return _request(
        client.transaction(),
        client,
        draft,
        policy,
        session_id,
        rep_id,
        reason,
        now,
        order_key,
        language,
    )


@transactional
def _request(
    transaction: Transaction,
    client: Client,
    draft: Draft,
    policy: OrderPolicy,
    session_id: str,
    rep_id: str,
    reason: ApprovalReason,
    now: datetime,
    order_key: str,
    language: str,
) -> tuple[str, str | None, str | None]:
    idem = client.collection("idempotency").document(approval_key(order_key))
    existing = idem.get(transaction=transaction).to_dict()
    if existing is not None:
        return "IDEMPOTENT_REPLAY", existing["approval_id"], existing["order_id"]

    customer_ref = client.collection("customers").document(draft.customer_id)
    customer_data = customer_ref.get(transaction=transaction).to_dict()
    if customer_data is None:
        return "NOT_FOUND", None, None
    customer = Customer.model_validate(customer_data)
    sku_refs = {
        line.sku_id: client.collection("skus").document(line.sku_id) for line in draft.lines
    }
    skus = {}
    for sku_id, ref in sku_refs.items():
        row = ref.get(transaction=transaction).to_dict()
        if row is None:
            return "NOT_FOUND", None, None
        skus[sku_id] = Sku.model_validate(row)
    if any(skus[line.sku_id].order_line(line.sku_id, line.qty) != line for line in draft.lines):
        return "READBACK_REQUIRED", None, None

    orders = client.collection("orders")
    recent = (
        orders.where(filter=FieldFilter("customer_id", "==", draft.customer_id))
        .where(filter=FieldFilter("created_at", ">=", now - policy.duplicate_window))
        .order_by("created_at", direction="DESCENDING")
        .stream(transaction=transaction)
    )
    _, issues = policy.check(
        customer, draft.lines, skus, [doc.to_dict() or {} for doc in recent], now
    )
    tier = highest_tier(issues)
    if tier == "T3":
        return next(issue.code for issue in issues if issue.tier == "T3"), None, None
    codes = {issue.code for issue in issues}
    duplicate_only = reason == "QTY_ANOMALY" and "DUPLICATE_SUSPECTED" in codes
    if tier != "T2" or not (reason in codes or duplicate_only):
        return "INVALID_STATE", None, None

    counters = client.collection("counters")
    order_counter = counters.document("orders")
    approval_counter = counters.document("approvals")
    order_current = order_counter.get(transaction=transaction).to_dict() or {}
    approval_current = approval_counter.get(transaction=transaction).to_dict() or {}
    number = order_current.get("value", FIRST_ORDER_NUMBER - 1) + 1
    order = orders.document(f"A-{number:04d}")
    while order.get(transaction=transaction).exists:
        number += 1
        order = orders.document(f"A-{number:04d}")
    ap_number = approval_current.get("value", FIRST_APPROVAL_NUMBER - 1) + 1
    approval = client.collection("approvals").document(f"AP-{ap_number:04d}")
    while approval.get(transaction=transaction).exists:
        ap_number += 1
        approval = client.collection("approvals").document(f"AP-{ap_number:04d}")

    transaction.set(order_counter, {"value": number})
    transaction.set(approval_counter, {"value": ap_number})
    transaction.create(
        order,
        {
            "customer_id": draft.customer_id,
            "rep_id": rep_id,
            "session_id": session_id,
            "status": "pending_approval",
            "lines": [line.model_dump() for line in draft.lines],
            "total": draft.total,
            "approval_id": approval.id,
            "idempotency_key": order_key,
            "created_at": now,
            "source": "voice",
        },
    )
    transaction.create(
        approval,
        {
            "order_id": order.id,
            "customer_id": draft.customer_id,
            "reason_code": reason,
            "status": "pending",
            "requested_by": rep_id,
            "approver": "O-01",
            "sent_via": "erp",
            "session_id": session_id,
            "draft_id": draft.id,
            "draft_version": draft.version,
            "language": language,
            "created_at": now,
        },
    )
    for line in draft.lines:
        transaction.update(
            sku_refs[line.sku_id], {"reserved": skus[line.sku_id].reserved + line.qty}
        )
        transaction.create(
            client.collection("stock_movements").document(),
            {
                "sku_id": line.sku_id,
                "order_id": order.id,
                "delta": -line.qty,
                "reason": "reserve",
                "created_at": now,
            },
        )
    transaction.create(idem, {"approval_id": approval.id, "order_id": order.id, "created_at": now})
    return "OK", approval.id, order.id


def record_delivery(client: Client, approval_id: str, wa_message_id: str | None) -> None:
    """Note how the owner was asked. The approval stays pending either way."""
    update: dict[str, object] = {"sent_via": "whatsapp" if wa_message_id else "erp"}
    if wa_message_id:
        update["wa_message_id"] = wa_message_id
    client.collection("approvals").document(approval_id).update(update)


# --- resolve ---------------------------------------------------------------------------------
def resolve_approval(
    approval_id: str,
    decision: Decision,
    *,
    via: str,
    client: Client | None = None,
    now: datetime | None = None,
) -> str:
    """Apply the owner's decision once. Returns OK, ALREADY_RESOLVED, EXPIRED or NOT_FOUND.

    An approval books the held order at once, whether or not the rep's session is still open.
    """
    client = client or _shared_client()
    now = now or datetime.now(UTC)
    code, status, session_id = _resolve(
        client.transaction(), client, approval_id, decision, via, now
    )
    logger.info(
        "wa_approval %s",
        {"approval_id": approval_id, "decision": decision, "via": via, "code": code},
    )
    if code in ("OK", "EXPIRED"):
        _trace(session_id, approval_id, status, via)
        _notify(
            {"approval_id": approval_id, "status": status, "via": via}
            | _book(client, approval_id, session_id, status, now)
        )
    elif code == "ALREADY_RESOLVED" and status == "approved" and decision == "approve":
        # The owner tapped again because the first booking failed (stock, hold, outage). Booking
        # is idempotent, so try once more; a tap on an order that is already booked does nothing.
        order_id = (get_approval(client, approval_id) or {}).get("order_id", "")
        held = (client.collection("orders").document(str(order_id)).get().to_dict() or {}).get(
            "status"
        ) == "pending_approval"
        if held:
            info = _book(client, approval_id, session_id, "approved", now)
            if info["order_status"] == "confirmed":
                _notify({"approval_id": approval_id, "status": "approved", "via": via} | info)
                return "OK"
    return code


def _book(
    client: Client, approval_id: str, session_id: object, status: str, now: datetime
) -> dict[str, object]:
    """Commit the order an approval was waiting for and say what happened to it."""
    approval = get_approval(client, approval_id) or {}
    order_id = str(approval.get("order_id", ""))
    if status == "approved":
        started = monotonic()
        try:
            code, _ = commit_approved(client, _policy(), approval_id, now=now)
        except Exception as error:
            logger.warning("Booking %s failed (%s)", order_id, type(error).__name__)
            code = "INTERNAL_ERROR"
        if isinstance(session_id, str):
            best_effort(trace_sink or emit)(
                session_id,
                "commit",
                "rule",
                "approval_commit",
                "ok" if code in ("OK", "IDEMPOTENT_REPLAY") else "error",
                int((monotonic() - started) * 1000),
                {"order_id": order_id, "approval_id": approval_id, "code": code},
            )
        if code not in ("OK", "IDEMPOTENT_REPLAY"):
            logger.warning("Approved order %s was not booked (%s)", order_id, code)
    order = client.collection("orders").document(order_id).get().to_dict() or {}
    customer = client.collection("customers").document(str(order.get("customer_id"))).get()
    return {
        "order_id": order_id,
        "order_status": order.get("status", "missing"),
        "total": order.get("total", 0),
        "customer": (customer.to_dict() or {}).get("name", ""),
    }


_cached_policy: OrderPolicy | None = None


def _policy() -> OrderPolicy:
    global _cached_policy
    if _cached_policy is None:
        _cached_policy = OrderPolicy(load_pack("distributor_orders"))
    return _cached_policy


def expire_approval(
    approval_id: str, *, client: Client | None = None, now: datetime | None = None
) -> str:
    """Reject a pending approval that passed its timeout and release its reservation."""
    client = client or _shared_client()
    now = now or datetime.now(UTC)
    code, status, session_id = _resolve(
        client.transaction(), client, approval_id, "reject", "timeout", now
    )
    if code == "OK":
        # `released`: the owner had approved but the order never booked, so it is let go.
        outcome = "released" if status == "released" else "expired"
        _trace(session_id, approval_id, outcome, "timeout")
        _notify(
            {"approval_id": approval_id, "status": outcome, "via": "timeout"}
            | _book(client, approval_id, session_id, outcome, now)
        )
    return code


def cancel_approval(client: Client, approval_id: str, *, now: datetime) -> str:
    """Withdraw an approval because its draft changed. Releases the reservation."""
    code, _, session_id = _resolve(
        client.transaction(), client, approval_id, "reject", "superseded", now
    )
    if code == "OK":
        _trace(session_id, approval_id, "withdrawn", "superseded")
    return code


@transactional
def _resolve(
    transaction: Transaction,
    client: Client,
    approval_id: str,
    decision: Decision,
    via: str,
    now: datetime,
) -> tuple[str, str, object]:
    approval_ref = client.collection("approvals").document(approval_id)
    approval = approval_ref.get(transaction=transaction).to_dict()
    if approval is None:
        return "NOT_FOUND", "missing", None
    session_id = approval.get("session_id")
    order_ref = client.collection("orders").document(approval["order_id"])
    still_held = (order_ref.get(transaction=transaction).to_dict() or {}).get(
        "status"
    ) == "pending_approval"
    withdrawable = (
        via in ("superseded", "timeout") and approval["status"] == "approved" and still_held
    )
    if approval["status"] != "pending" and not withdrawable:
        return "ALREADY_RESOLVED", approval["status"], session_id
    due = now - approval["created_at"] > TIMEOUT
    approve = decision == "approve" and not due
    if approve:
        transaction.update(
            approval_ref, {"status": "approved", "resolved_at": now, "resolved_via": via}
        )
        return "OK", "approved", session_id

    order = order_ref.get(transaction=transaction).to_dict() or {}
    holding = order.get("status") == "pending_approval"
    sku_refs = {
        line["sku_id"]: client.collection("skus").document(line["sku_id"])
        for line in order.get("lines", [])
    }
    skus = {sku_id: ref.get(transaction=transaction).to_dict() for sku_id, ref in sku_refs.items()}
    was_approved = approval["status"] == "approved"
    if was_approved:
        # The owner's approval stays on record; only the unbooked order is let go.
        transaction.update(approval_ref, {"released_at": now})
    else:
        transaction.update(
            approval_ref,
            {"status": "rejected", "resolved_at": now, "resolved_via": "timeout" if due else via},
        )
    if not holding:
        # The order already left pending_approval: only the approval record changes.
        return (
            ("EXPIRED", "expired", session_id)
            if due and decision == "approve"
            else (
                "OK",
                "rejected",
                session_id,
            )
        )
    transaction.update(order_ref, {"status": "rejected"})
    for line in order.get("lines", []):
        row = skus[line["sku_id"]]
        if row is not None:
            transaction.update(
                sku_refs[line["sku_id"]], {"reserved": max(0, row["reserved"] - line["qty"])}
            )
        transaction.create(
            client.collection("stock_movements").document(),
            {
                "sku_id": line["sku_id"],
                "order_id": approval["order_id"],
                "delta": line["qty"],
                "reason": "release",
                "created_at": now,
            },
        )
    if due and decision == "approve":
        return "EXPIRED", "expired", session_id
    return "OK", "released" if was_approved else "rejected", session_id
