"""Approval resolution stub for SP2."""

import json
import logging
from collections.abc import Iterable
from typing import Literal

from app.tool_models import ApprovalReason, ValidationIssue

Decision = Literal["approve", "reject"]
logger = logging.getLogger(__name__)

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


def resolve_approval(approval_id: str, decision: Decision, *, via: str) -> None:
    logger.info(
        "wa_approval %s",
        json.dumps({"approval_id": approval_id, "decision": decision, "via": via}),
    )
