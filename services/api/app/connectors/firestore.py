"""Read-side ERP interface and its DistroOS implementation."""

from typing import Protocol

from firebase_admin.firestore import Client, DocumentSnapshot

type Record = dict[str, object]


class ErpConnector(Protocol):
    def get_customer(self, customer_id: str) -> Record | None: ...
    def list_customers(self) -> list[Record]: ...
    def get_sku(self, sku_id: str) -> Record | None: ...
    def list_skus(self) -> list[Record]: ...
    def get_order(self, order_id: str) -> Record | None: ...
    def get_delivery(self, order_id: str) -> Record | None: ...


class FirestoreConnector:
    def __init__(self, project: str) -> None:
        self._client = Client(project=project)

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

    def get_delivery(self, order_id: str) -> Record | None:
        return self._get("deliveries", order_id, "order_id")

    def _get(self, collection: str, document_id: str, id_field: str) -> Record | None:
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
