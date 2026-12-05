"""Reverse a posted order without deleting its audit trail."""

from datetime import datetime

from firebase_admin.firestore import Client, Transaction, transactional
from google.cloud.firestore_v1.base_document import DocumentSnapshot
from google.cloud.firestore_v1.base_query import FieldFilter

from app.engine.catalog import Customer, Sku
from app.tool_models import OrderLine, UndoOrderData

ALREADY_DISPATCHED = "already_dispatched"


def commit_undo(
    client: Client,
    *,
    order_id: str | None,
    session_id: str,
    now: datetime,
    own_session_only: bool = False,
) -> tuple[str, UndoOrderData | None]:
    orders = client.collection("orders")
    if order_id is None:
        mine = list(orders.where(filter=FieldFilter("session_id", "==", session_id)).stream())
        # The latest order that can still be undone, so a second undo reaches the one before.
        live = [doc for doc in mine if doc.get("status") == "confirmed"]
        last = max(live, key=lambda doc: (doc.get("created_at"), doc.id), default=None)
        if last is None:
            return "NOT_FOUND", None
        order_id = last.id
    if not order_id or "/" in order_id or order_id in (".", ".."):
        return "NOT_FOUND", None

    code = _undo(
        client.transaction(), client, order_id, now, session_id if own_session_only else None
    )
    if code != "OK":
        return code, None
    stored = orders.document(order_id).get().to_dict()
    if stored is None or stored.get("status") != "undone":
        return "INTERNAL_ERROR", None
    return "OK", UndoOrderData(order_id=order_id, status="undone")


def latest_confirmed(client: Client, session_id: str) -> tuple[str, int, str, bool] | None:
    """This session's newest still-confirmed order: (id, total, customer name, is it also the
    newest order of any status). A newer pending, delivered or undone order makes that False."""
    docs = list(
        client.collection("orders")
        .where(filter=FieldFilter("session_id", "==", session_id))
        .stream()
    )

    def key(doc: DocumentSnapshot) -> tuple[datetime, str]:
        return doc.get("created_at"), doc.id

    live = [doc for doc in docs if doc.get("status") == "confirmed"]
    if not live:
        return None
    last = max(live, key=key)
    row = client.collection("customers").document(last.get("customer_id")).get().to_dict() or {}
    name = str(row.get("name") or last.get("customer_id"))
    return last.id, last.get("total"), name, key(max(docs, key=key)) == key(last)


@transactional
def _undo(
    transaction: Transaction,
    client: Client,
    order_id: str,
    now: datetime,
    only_session: str | None,
) -> str:
    order = client.collection("orders").document(order_id)
    stored = order.get(transaction=transaction).to_dict()
    if stored is None or (only_session is not None and stored.get("session_id") != only_session):
        return "NOT_FOUND"
    if "dispatched_at" in stored:
        return ALREADY_DISPATCHED
    if stored["status"] != "confirmed":
        return "UNDO_NOT_ALLOWED"
    delivery = client.collection("deliveries").document(order_id).get(transaction=transaction)
    if delivery.exists and delivery.get("status") == "delivered":
        return "UNDO_NOT_ALLOWED"

    ledger = client.collection("ledger")
    debits = list(
        ledger.where(filter=FieldFilter("order_id", "==", order_id))
        .where(filter=FieldFilter("type", "==", "debit"))
        .limit(2)
        .stream(transaction=transaction)
    )
    if len(debits) != 1:
        return "UNDO_NOT_ALLOWED"
    debit = debits[0]
    amount = debit.get("amount")
    customer_id = stored["customer_id"]
    if (
        type(amount) is not int
        or amount != stored["total"]
        or debit.get("customer_id") != customer_id
    ):
        return "UNDO_NOT_ALLOWED"

    customer_ref = client.collection("customers").document(customer_id)
    row = customer_ref.get(transaction=transaction).to_dict()
    if row is None:
        return "NOT_FOUND"
    customer = Customer.model_validate(row)
    restore: dict[str, int] = {}
    for line in stored["lines"]:
        item = OrderLine.model_validate(line)
        restore[item.sku_id] = restore.get(item.sku_id, 0) + item.qty
    sku_refs = {sku_id: client.collection("skus").document(sku_id) for sku_id in restore}
    stocks = {}
    for sku_id, ref in sku_refs.items():
        row = ref.get(transaction=transaction).to_dict()
        if row is None:
            return "NOT_FOUND"
        stocks[sku_id] = Sku.model_validate(row).stock

    transaction.update(order, {"status": "undone"})
    transaction.update(customer_ref, {"outstanding": customer.outstanding - amount})
    transaction.create(
        ledger.document(f"{order_id}-reversal"),
        {
            "customer_id": customer_id,
            "order_id": order_id,
            "type": "reversal",
            "amount": amount,
            "reason": "undo",
            "created_at": now,
            "reverses": debit.id,
        },
    )
    for sku_id, qty in restore.items():
        transaction.update(sku_refs[sku_id], {"stock": stocks[sku_id] + qty})
        transaction.create(
            client.collection("stock_movements").document(),
            {
                "sku_id": sku_id,
                "order_id": order_id,
                "delta": qty,
                "reason": "undo",
                "created_at": now,
            },
        )
    return "OK"
