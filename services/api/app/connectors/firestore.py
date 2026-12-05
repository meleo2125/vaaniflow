"""Read-side ERP interface and its DistroOS implementation."""

from datetime import datetime
from typing import Protocol

from firebase_admin.firestore import Client, DocumentSnapshot
from google.cloud.firestore_v1.base_query import FieldFilter

type Record = dict[str, object]


class ErpConnector(Protocol):
    def get_customer(self, customer_id: str) -> Record | None: ...
    def list_customers(self) -> list[Record]: ...
    def get_sku(self, sku_id: str) -> Record | None: ...
    def list_skus(self) -> list[Record]: ...
    def get_order(self, order_id: str) -> Record | None: ...
    def list_recent_orders(self, customer_id: str, since: datetime) -> list[Record]: ...
    def list_orders(self, limit: int) -> list[Record]: ...
    def get_delivery(self, order_id: str) -> Record | None: ...
    def list_pending_approvals(self) -> list[Record]: ...


class FirestoreConnector:
    def __init__(self, project: str, *, client: Client | None = None) -> None:
        self._client = client if client is not None else Client(project=project)

    def get_customer(self, customer_id: str) -> Record | None:
        return self._get("customers", customer_id, "customer_id")

    def list_customers(self) -> list[Record]:
        return self._list("customers", "customer_id")

    def get_sku(self, sku_id: str) -> Record | None:
        return self._get("skus", sku_id, "sku_id")

    def list_skus(self) -> list[Record]:
        return self._list("skus", "sku_id")

    def get_order(self, order_id: str) -> Record | None:
        return self._get("orders", order_id, "order_id")

    def list_recent_orders(self, customer_id: str, since: datetime) -> list[Record]:
        orders = (
            self._client.collection("orders")
            .where(filter=FieldFilter("customer_id", "==", customer_id))
            .where(filter=FieldFilter("created_at", ">=", since))
            .order_by("created_at", direction="DESCENDING")
        )
        return [self._record(order, "order_id") for order in orders.stream()]

    def list_orders(self, limit: int) -> list[Record]:
        """The newest orders, newest first, never more than `limit`."""
        newest = (
            self._client.collection("orders")
            .order_by("created_at", direction="DESCENDING")
            .limit(limit)
        )
        return [self._record(order, "order_id") for order in newest.stream()]

    def get_delivery(self, order_id: str) -> Record | None:
        return self._get("deliveries", order_id, "order_id")

    def list_pending_approvals(self) -> list[Record]:
        pending = (
            self._client.collection("approvals")
            .where(filter=FieldFilter("status", "==", "pending"))
            .order_by("created_at")
            .limit(50)
        )
        return [self._record(snapshot, "approval_id") for snapshot in pending.stream()]

    def _get(self, collection: str, document_id: str, id_field: str) -> Record | None:
        if not document_id or "/" in document_id or document_id in (".", ".."):
            return None
        snapshot = self._client.collection(collection).document(document_id).get()
        return self._record(snapshot, id_field) if snapshot.exists else None

    def _list(self, collection: str, id_field: str) -> list[Record]:
        return [
            self._record(snapshot, id_field)
            for snapshot in self._client.collection(collection).stream()
        ]

    @staticmethod
    def _record(snapshot: DocumentSnapshot, id_field: str) -> Record:
        return {**(snapshot.to_dict() or {}), id_field: snapshot.id}
