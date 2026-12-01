"""Commit and verify a confirmed order using one Firestore transaction."""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from typing import TYPE_CHECKING

from firebase_admin.firestore import Client, Transaction, transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from app.engine.catalog import Customer, Sku
from app.engine.policy import OrderPolicy, highest_tier
from app.tool_models import ConfirmOrderData

if TYPE_CHECKING:
    from app.engine.drafts import Draft

# DEMO_SCRIPT.md starts at A-1042 after the synthetic order history.
FIRST_ORDER_NUMBER = 1042


def idempotency_key(session_id: str, draft_id: str, version: int) -> str:
    return sha256(f"{session_id}{draft_id}{version}".encode()).hexdigest()


def commit_order(
    client: Client,
    draft: Draft,
    policy: OrderPolicy,
    *,
    session_id: str,
    rep_id: str,
    now: datetime,
    rep_confirmed: bool,
    last_user_turn: tuple[datetime, str] | None,
    replaces: str | None = None,
) -> tuple[str, ConfirmOrderData | None]:
    key = idempotency_key(session_id, draft.id, draft.version)
    code, order_id = _commit(
        client.transaction(),
        client,
        draft,
        policy,
        session_id,
        rep_id,
        now,
        key,
        _confirmation_gate(draft, rep_confirmed, last_user_turn),
        replaces,
    )
    if order_id is None:
        return code, None
    stored = client.collection("orders").document(order_id).get().to_dict()
    if stored is None or stored.get("idempotency_key") != key:
        return "INTERNAL_ERROR", None
    current = stored["status"]
    if code == "OK" and current != "confirmed":
        return "INVALID_STATE", None
    if current != "confirmed":
        return code, ConfirmOrderData(
            order_id=order_id,
            status=current,
            total=stored["total"],
            next="Report the current order status and do not claim a new order.",
        )
    return code, ConfirmOrderData(order_id=order_id, status=current, total=stored["total"])


def _confirmation_gate(
    draft: Draft,
    rep_confirmed: bool,
    turn: tuple[datetime, str] | None,
) -> str | None:
    validation = draft.validation
    if validation is not None and validation.requires_approval:
        return "APPROVAL_PENDING"
    if draft.readback_version != draft.version or draft.readback_at is None:
        return "READBACK_REQUIRED"
    if not rep_confirmed or turn is None or turn[0] <= draft.readback_at or not turn[1]:
        return "NO_USER_CONFIRMATION"
    if (
        validation is None
        or validation.state != "validated"
        or validation.blocked
        or validation.low_confidence_slots
        or not draft.lines
    ):
        return "INVALID_STATE"
    return None


@transactional
def _commit(
    transaction: Transaction,
    client: Client,
    draft: Draft,
    policy: OrderPolicy,
    session_id: str,
    rep_id: str,
    now: datetime,
    key: str,
    gate_code: str | None,
    replaces: str | None = None,
) -> tuple[str, str | None]:
    idem = client.collection("idempotency").document(key)
    existing = idem.get(transaction=transaction).to_dict()
    if existing is not None:
        return "IDEMPOTENT_REPLAY", existing["order_id"]
    if gate_code:
        return gate_code, None

    customer_ref = client.collection("customers").document(draft.customer_id)
    customer_data = customer_ref.get(transaction=transaction).to_dict()
    if customer_data is None:
        return "NOT_FOUND", None
    customer = Customer.model_validate(customer_data)
    sku_refs = {
        line.sku_id: client.collection("skus").document(line.sku_id) for line in draft.lines
    }
    skus = {}
    for sku_id, ref in sku_refs.items():
        row = ref.get(transaction=transaction).to_dict()
        if row is None:
            return "NOT_FOUND", None
        skus[sku_id] = Sku.model_validate(row)

    if any(skus[line.sku_id].stock - skus[line.sku_id].reserved < line.qty for line in draft.lines):
        return "OUT_OF_STOCK", None
    if any(skus[line.sku_id].order_line(line.sku_id, line.qty) != line for line in draft.lines):
        return "READBACK_REQUIRED", None

    orders = client.collection("orders")
    recent = (
        orders.where(filter=FieldFilter("customer_id", "==", draft.customer_id))
        .where(filter=FieldFilter("created_at", ">=", now - policy.duplicate_window))
        .order_by("created_at", direction="DESCENDING")
        .stream(transaction=transaction)
    )
    credit, issues = policy.check(
        customer,
        draft.lines,
        skus,
        [doc.to_dict() or {} for doc in recent],
        now,
    )
    tier = highest_tier(issues)
    if tier == "T3":
        return next(issue.code for issue in issues if issue.tier == "T3"), None
    if tier == "T2":
        return "APPROVAL_PENDING", None

    counter = client.collection("counters").document("orders")
    current = counter.get(transaction=transaction).to_dict() or {}
    number = current.get("value", FIRST_ORDER_NUMBER - 1) + 1
    order = orders.document(f"A-{number:04d}")
    while order.get(transaction=transaction).exists:
        number += 1
        order = orders.document(f"A-{number:04d}")

    # An order this session undid and the rep re-entered is linked both ways (D-66).
    link = None
    if replaces is not None:
        old_ref = orders.document(replaces)
        old_order = old_ref.get(transaction=transaction).to_dict() or {}
        if (
            old_order.get("status") == "undone"
            and old_order.get("session_id") == session_id
            and not old_order.get("replaced_by")
        ):
            link = old_ref

    transaction.set(counter, {"value": number})
    if link is not None:
        transaction.update(link, {"replaced_by": order.id})
    transaction.create(
        order,
        {
            "customer_id": draft.customer_id,
            "rep_id": rep_id,
            "session_id": session_id,
            "status": "confirmed",
            "lines": [line.model_dump() for line in draft.lines],
            "total": draft.total,
            "idempotency_key": key,
            "created_at": now,
            "confirmed_at": now,
            "source": "voice",
            "readback_version": draft.version,
            **({"replaces": replaces} if link is not None else {}),
        },
    )
    for line in draft.lines:
        transaction.update(sku_refs[line.sku_id], {"stock": skus[line.sku_id].stock - line.qty})
        transaction.create(
            client.collection("stock_movements").document(),
            {
                "sku_id": line.sku_id,
                "order_id": order.id,
                "delta": -line.qty,
                "reason": "order",
                "created_at": now,
            },
        )
    transaction.create(
        client.collection("ledger").document(f"{order.id}-debit"),
        {
            "customer_id": draft.customer_id,
            "order_id": order.id,
            "type": "debit",
            "amount": draft.total,
            "reason": "order",
            "created_at": now,
        },
    )
    transaction.update(customer_ref, {"outstanding": credit.projected})
    transaction.create(idem, {"order_id": order.id, "created_at": now})
    return "OK", order.id
