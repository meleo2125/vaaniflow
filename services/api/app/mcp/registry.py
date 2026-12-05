"""Which tools have a handler, and the access class each one must carry.

`app.agent.tools.dispatch` is the handler: it validates the arguments and calls the engine. The
class is fixed here, not in a pack's YAML, so a pack cannot turn a write tool into a read tool.
"""

from typing import Literal

type Access = Literal["read", "draft", "gated"]

REQUIRED_ACCESS: dict[str, Access] = {
    "find_customer": "read",
    "find_sku": "read",
    "list_customers": "read",
    "area_pending": "read",
    "describe_data": "read",
    "query_data": "read",
    "stock_check": "read",
    "recent_orders": "read",
    "get_order": "read",
    "credit_exposure": "read",
    "list_pending_approvals": "read",
    "draft_order": "draft",
    "request_approval": "gated",
    "confirm_order": "gated",
    "undo_order": "gated",
}
