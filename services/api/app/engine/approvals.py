"""Approval resolution stub for SP2."""

import json
import logging
from typing import Literal

Decision = Literal["approve", "reject"]
logger = logging.getLogger(__name__)


def resolve_approval(approval_id: str, decision: Decision, *, via: str) -> None:
    logger.info(
        "wa_approval %s",
        json.dumps({"approval_id": approval_id, "decision": decision, "via": via}),
    )
