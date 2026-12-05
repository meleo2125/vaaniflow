"""Client events for the order draft and its approval (contracts/ws_protocol.md)."""

from typing import Any

LINE_FIELDS = ("sku_id", "name", "qty", "unit", "price", "line_total")


def draft_event(data: dict[str, Any]) -> dict[str, Any]:
    """The `draft.update` event from an `update_order` result. Only fully priced lines are shown."""
    draft: dict[str, Any] = {
        "draft_id": data["draft_id"],
        "version": data["version"],
        "state": data["state"],
        "lines": [
            {field: line[field] for field in LINE_FIELDS}
            for line in data["lines"]
            if all(line.get(field) is not None for field in LINE_FIELDS)
        ],
        "total": data["total"],
        "issues": data.get("issues") or [],
        "readback_done": False,
    }
    for key in ("customer", "credit"):
        if key in data:
            draft[key] = data[key]
    return {"type": "draft.update", "draft": draft}


def approval_event(approval_id: str, status: str) -> dict[str, str]:
    """`approval.update`. An expired approval is rejected in the record, so it is rejected here."""
    return {
        "type": "approval.update",
        "approval_id": approval_id,
        "status": "rejected" if status in ("expired", "released") else status,
    }
