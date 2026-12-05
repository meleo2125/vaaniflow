"""Load and commit the synthetic DistroOS baseline."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from firebase_admin.firestore import Client

# Orders loaded from the fixtures carry this session id: history, not a rep's visit.
SEED_SESSION = "seed-history"
SEED_DIR = Path(__file__).resolve().parents[4] / "seed"
BUSINESS_COLLECTIONS = (
    "customers",
    "skus",
    "orders",
    "deliveries",
    "ledger",
    "stock_movements",
    "approvals",
    "idempotency",
    "counters",
)

type Document = dict[str, Any]
type Documents = dict[str, dict[str, Document]]


def _load_fixture(collection: str, id_field: str) -> dict[str, Document]:
    rows = json.loads((SEED_DIR / f"{collection}.json").read_text(encoding="utf-8"))
    return {row.pop(id_field): row for row in rows}


def _order_lines(lines: list[Document], skus: dict[str, Document]) -> list[Document]:
    return [
        {**line, "name": skus[line["sku_id"]]["name"], "unit": skus[line["sku_id"]]["unit"]}
        for line in lines
    ]


def _confirmed_order(
    order_id: str, order: Document, created_at: datetime, skus: dict[str, Document]
) -> Document:
    return {
        **order,
        "lines": _order_lines(order["lines"], skus),
        "session_id": SEED_SESSION,
        "idempotency_key": f"seed-{order_id}",
        "created_at": created_at,
        "confirmed_at": created_at,
        "readback_version": 1,
    }


def load_seed_documents(now: datetime) -> Documents:
    customers = _load_fixture("customers", "customer_id")
    skus = _load_fixture("skus", "sku_id")
    orders = _load_fixture("orders", "order_id")
    delivery_fixtures = _load_fixture("deliveries", "order_id")

    for customer in customers.values():
        customer["created_at"] = now
    for sku in skus.values():
        if sku.get("substitute_sku_id") is None:
            sku.pop("substitute_sku_id", None)
    for order_id, order in orders.items():
        created_at = now - timedelta(hours=order.pop("hours_ago"))
        orders[order_id] = _confirmed_order(order_id, order, created_at, skus)

    deliveries = {}
    for order_id, fixture in delivery_fixtures.items():
        orders[order_id] = _confirmed_order(
            order_id,
            {
                "customer_id": fixture["customer_id"],
                "lines": fixture["lines"],
                "total": fixture["total"],
                "rep_id": "R-01",
                "status": "confirmed",
                "source": "voice",
            },
            now,
            skus,
        )
        deliveries[order_id] = {
            "driver_id": fixture["driver_id"],
            "status": fixture["status"],
            "delivered_lines": [],
            "cod_expected": fixture["cod_expected"],
            "cod_collected": 0,
            "cod_mode": None,
            "updated_at": now,
        }
    return {"customers": customers, "skus": skus, "orders": orders, "deliveries": deliveries}


def commit_seed(project: str, *, reset: bool = False, allow_remote: bool = False) -> dict[str, int]:
    """Create the baseline, or atomically replace business data on the local emulator.

    `allow_remote` also permits a reset of Cloud Firestore (no emulator configured). An emulator
    that is not on loopback is always refused.
    """
    if reset:
        host = os.environ.get("FIRESTORE_EMULATOR_HOST", "")
        cloud = allow_remote and not host
        if not cloud and urlsplit(f"//{host}").hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("--reset requires a loopback Firestore emulator")

    documents = load_seed_documents(datetime.now(UTC))
    client = Client(project=project)
    try:
        batch = client.batch()
        if reset:
            for name in BUSINESS_COLLECTIONS:
                seed_ids = documents.get(name, {})
                for snapshot in client.collection(name).stream():
                    if snapshot.id not in seed_ids:
                        batch.delete(snapshot.reference)

        write = batch.set if reset else batch.create
        for name, records in documents.items():
            collection = client.collection(name)
            for document_id, record in records.items():
                write(collection.document(document_id), record)
        batch.commit()
    finally:
        client.close()
    return {name: len(records) for name, records in documents.items()}
