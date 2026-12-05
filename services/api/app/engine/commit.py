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
    return code, ConfirmOrderData(
        order_id=order_id,
        status=current,
        total=stored["total"],
        next=(
            "If the rep says wapas karo, undo or cancel, call undo_order with no arguments. "
            "Never say an order is cancelled unless undo_order returned ok."
        ),
    )


def _confirmation_gate(
    draft: Draft,
    rep_confirmed: bool,
    turn: tuple[datetime, str] | None,
) -> str | None:
    validation = draft.validation
    if validation is not None and validation.requires_approval and draft.approval_id is None:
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

    orders = client.collection("orders")
    # An approved order already holds its stock and exists as pending_approval.
    held = None
    if draft.approval_id is not None:
        approval = (
            client.collection("approvals")
            .document(draft.approval_id)
            .get(transaction=transaction)
            .to_dict()
        )
        if (
            approval is None
            or approval.get("draft_id") != draft.id
            or approval.get("draft_version") != draft.version
            or approval["status"] == "pending"
        ):
            return "APPROVAL_PENDING", None
        if approval["status"] != "approved":
            return "INVALID_STATE", None
        held = orders.document(approval["order_id"])
        pending = held.get(transaction=transaction).to_dict()
        if (
            pending is None
            or pending["status"] != "pending_approval"
            or pending.get("idempotency_key") != key
        ):
            return "INVALID_STATE", None
        skus = {
            line.sku_id: skus[line.sku_id].model_copy(
                update={"reserved": max(0, skus[line.sku_id].reserved - line.qty)}
            )
            for line in draft.lines
        }

    if any(skus[line.sku_id].stock - skus[line.sku_id].reserved < line.qty for line in draft.lines):
        return "OUT_OF_STOCK", None
    if any(skus[line.sku_id].order_line(line.sku_id, line.qty) != line for line in draft.lines):
        return "READBACK_REQUIRED", None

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
        [
            doc.to_dict() or {}
            for doc in recent
            if (doc.to_dict() or {}).get("idempotency_key") != key
        ],
        now,
    )
    tier = highest_tier(issues)
    if tier == "T3":
        return next(issue.code for issue in issues if issue.tier == "T3"), None
    if tier == "T2" and held is None:
        return "APPROVAL_PENDING", None

    if held is not None:
        order = held
    else:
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

    if held is None:
        transaction.set(counter, {"value": number})
    if link is not None:
        transaction.update(link, {"replaced_by": order.id})
    fields = {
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
    }
    if held is None:
        transaction.create(order, fields)
    else:
        transaction.update(
            order,
            {
                "status": "confirmed",
                "confirmed_at": now,
                "readback_version": draft.version,
                **({"replaces": replaces} if link is not None else {}),
            },
        )
    for line in draft.lines:
        sku = skus[line.sku_id]
        transaction.update(
            sku_refs[line.sku_id],
            {"stock": sku.stock - line.qty, "reserved": sku.reserved},
        )
        if held is not None:
            # Undo the reservation entry so the movements still sum to -qty.
            transaction.create(
                client.collection("stock_movements").document(),
                {
                    "sku_id": line.sku_id,
                    "order_id": order.id,
                    "delta": line.qty,
                    "reason": "release",
                    "created_at": now,
                },
            )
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


def commit_approved(
    client: Client, policy: OrderPolicy, approval_id: str, *, now: datetime
) -> tuple[str, str | None]:
    """Book the order an owner approved, with no rep in the loop.

    The order was validated and held when the approval was requested, and the owner's tap is the
    human gate, so the rep's read-back and yes are not asked for again. The same transaction as
    a rep commit runs, against the same idempotency key, so a repeat books nothing twice.
    """
    from app.engine.confidence import SpeechEvidence
    from app.engine.drafts import Draft
    from app.tool_models import OrderLine

    approval = client.collection("approvals").document(approval_id).get().to_dict() or {}
    held = client.collection("orders").document(str(approval.get("order_id"))).get().to_dict()
    if held is None or approval.get("status") != "approved":
        return "NOT_FOUND" if held is None else "INVALID_STATE", None
    draft = Draft(
        id=str(approval["draft_id"]),
        version=int(approval["draft_version"]),
        customer_id=str(held["customer_id"]),
        lines=[OrderLine.model_validate(line) for line in held["lines"]],
        customer_evidence=SpeechEvidence(),
        sku_evidence={},
        qty_evidence={},
        approval_id=approval_id,
    )
    code, order_id = _commit(
        client.transaction(),
        client,
        draft,
        policy,
        str(approval["session_id"]),
        str(approval["requested_by"]),
        now,
        str(held["idempotency_key"]),
        None,
    )
    if order_id is not None and code in ("OK", "IDEMPOTENT_REPLAY"):
        client.collection("approvals").document(approval_id).update({"committed_at": now})
    return code, order_id
