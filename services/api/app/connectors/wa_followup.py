"""WhatsApp messages sent after the owner decides: a receipt to the owner and, once the order is
booked, a confirmation to the retailer. Both use the language stored on the approval.

Sending is best effort: a failed message is traced and logged by class name, and never changes an
order. The retailer message goes only to the demo retailer (`RETAILER_CUSTOMER_ID`, default C-001)
because the seed holds masked numbers and one real phone plays that retailer.
"""

import asyncio
import logging
import os

from firebase_admin.firestore import Client

from app.connectors import whatsapp
from app.connectors.wa_text import (
    Line,
    owner_receipt,
    retailer_cancellation,
    retailer_confirmation,
)
from app.engine import approvals
from app.engine.trace import best_effort, emit

logger = logging.getLogger(__name__)


async def _send(session_id: object, to: str | None, text: str, name: str, order_id: str) -> None:
    if not to:
        return
    status = "ok"
    try:
        await whatsapp.send_text(to, text)
    except Exception as error:
        status = "error"
        # WhatsAppError text is written to be safe: status and Meta error code, never a number.
        reason = str(error) if isinstance(error, whatsapp.WhatsAppError) else type(error).__name__
        logger.warning("WhatsApp follow-up failed (%s)", reason)
    if isinstance(session_id, str):
        await asyncio.to_thread(
            best_effort(emit),
            session_id,
            "notify",
            "system",
            name,
            status,
            0,
            {"order_id": order_id},
        )


def _load(client: Client, approval_id: str) -> tuple[dict, dict, dict] | None:
    approval = approvals.get_approval(client, approval_id)
    if approval is None:
        return None
    order = client.collection("orders").document(str(approval["order_id"])).get().to_dict() or {}
    customer_id = str(order.get("customer_id"))
    customer = client.collection("customers").document(customer_id).get().to_dict() or {}
    return approval, order, {"id": customer_id, **customer}


async def announce(approval_id: str, *, client: Client | None = None) -> None:
    """Tell the owner what happened to the approval and, if it booked, the retailer."""
    try:
        client = client or approvals._shared_client()
        loaded = await asyncio.to_thread(_load, client, approval_id)
        if loaded is None:
            return
        approval, order, customer = loaded
        language = str(approval.get("language", "en"))
        order_id = str(approval["order_id"])
        total = int(order.get("total", 0))
        booked = order.get("status") == "confirmed"
        if approval["status"] == "approved":
            decision = (
                "approved"
                if booked
                else "released"
                if approval.get("released_at")
                else ("approved_not_booked")
            )
        else:
            decision = "expired" if approval.get("resolved_via") == "timeout" else "rejected"
        receipt = owner_receipt(
            language, approval_id=approval_id, order_id=order_id, decision=decision, total=total
        )
        session_id = approval.get("session_id")
        await _send(session_id, os.getenv("OWNER_WHATSAPP"), receipt, "wa_owner_receipt", order_id)
        if booked and customer["id"] == os.getenv("RETAILER_CUSTOMER_ID", "C-001"):
            lines = [
                Line(str(row["name"]), int(row["qty"]), str(row["unit"]), int(row["line_total"]))
                for row in order.get("lines", [])
            ]
            text = retailer_confirmation(
                language,
                customer=str(customer.get("name", "")),
                order_id=order_id,
                lines=lines,
                total=total,
            )
            await _send(session_id, os.getenv("RETAILER_WHATSAPP"), text, "wa_retailer", order_id)
    except Exception as error:
        logger.warning("WhatsApp follow-up skipped (%s)", type(error).__name__)


async def announce_undo(order_id: str, *, client: Client | None = None) -> None:
    """The rep undid an order that went through an approval: tell the owner and the retailer.

    The retailer was only ever told about orders that were booked after an approval, so only
    those get a cancellation.
    """
    try:
        client = client or approvals._shared_client()
        order = await asyncio.to_thread(
            lambda: client.collection("orders").document(order_id).get().to_dict() or {}
        )
        approval_id = order.get("approval_id")
        if order.get("status") != "undone" or not approval_id:
            return
        loaded = await asyncio.to_thread(_load, client, str(approval_id))
        if loaded is None:
            return
        approval, order, customer = loaded
        language = str(approval.get("language", "en"))
        total = int(order.get("total", 0))
        session_id = approval.get("session_id")
        receipt = owner_receipt(
            language,
            approval_id=str(approval_id),
            order_id=order_id,
            decision="undone",
            total=total,
        )
        await _send(session_id, os.getenv("OWNER_WHATSAPP"), receipt, "wa_owner_undo", order_id)
        if customer["id"] == os.getenv("RETAILER_CUSTOMER_ID", "C-001"):
            text = retailer_cancellation(
                language, customer=str(customer.get("name", "")), order_id=order_id, total=total
            )
            await _send(
                session_id, os.getenv("RETAILER_WHATSAPP"), text, "wa_retailer_undo", order_id
            )
    except Exception as error:
        logger.warning("WhatsApp undo follow-up skipped (%s)", type(error).__name__)
