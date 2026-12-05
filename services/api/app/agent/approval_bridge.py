"""Carry owner approval decisions from the webhook thread to the live session."""

import asyncio
import logging
import os
from collections.abc import Callable

from firebase_admin.firestore import Client
from google.cloud.firestore_v1.base_query import FieldFilter

from app.connectors import wa_followup, whatsapp
from app.engine import approvals


def owner_sender(loop: asyncio.AbstractEventLoop) -> Callable[[str, str], str | None]:
    """A blocking sender for the engine thread. Without a configured owner it sends nothing."""

    def send(approval_id: str, text: str) -> str | None:
        owner = os.getenv("OWNER_WHATSAPP")
        if not owner:
            return None
        future = asyncio.run_coroutine_threadsafe(
            whatsapp.send_approval_buttons(owner, approval_id, text), loop
        )
        return future.result(timeout=20)

    return send


logger = logging.getLogger(__name__)

# An approval outlives the rep's session (the rep moves on), so its expiry timer belongs to the
# server process, not to the session. A restart loses the timers (known gap, docs/DEPLOY.md).
_timers: dict[str, asyncio.TimerHandle] = {}


class ApprovalBridge:
    def __init__(self, loop: asyncio.AbstractEventLoop, client: Client) -> None:
        self.loop = loop
        self.client = client
        self.events: asyncio.Queue[dict[str, object]] = asyncio.Queue()

    def push(self, event: dict[str, object]) -> None:
        """Engine callback; may run on any thread."""
        self.loop.call_soon_threadsafe(self.events.put_nowait, event)

    def watch(self, approval_id: str) -> None:
        """Expire the approval after the owner's time limit if nobody has answered."""
        if approval_id in _timers:
            return
        delay = approvals.TIMEOUT.total_seconds() + 1
        _timers[approval_id] = self.loop.call_later(
            delay, lambda: asyncio.ensure_future(_expire(approval_id))
        )

    def close(self) -> None:
        """The session is over. Pending approvals keep their timers."""


async def _expire(approval_id: str) -> None:
    _timers.pop(approval_id, None)
    # The session's own Firestore client may be closed by now: use the server's shared one.
    code = await asyncio.to_thread(approvals.expire_approval, approval_id)
    if code == "OK":
        await wa_followup.announce(approval_id)


async def rearm_pending(loop: asyncio.AbstractEventLoop) -> None:
    """After a restart the in-memory timers are gone: expire what is overdue, re-arm the rest."""
    from datetime import UTC, datetime

    def pending() -> list[tuple[str, datetime]]:
        client = approvals._shared_client()
        rows = (
            client.collection("approvals")
            .where(filter=FieldFilter("status", "==", "pending"))
            .stream()
        )
        return [(row.id, (row.to_dict() or {})["created_at"]) for row in rows]

    try:
        found = await asyncio.to_thread(pending)
    except Exception as error:
        logger.warning("Pending approvals could not be re-armed (%s)", type(error).__name__)
        return
    now = datetime.now(UTC)
    for approval_id, created_at in found:
        left = (created_at + approvals.TIMEOUT - now).total_seconds() + 1
        if left <= 0:
            await _expire(approval_id)
        elif approval_id not in _timers:
            _timers[approval_id] = loop.call_later(
                left, lambda a=approval_id: asyncio.ensure_future(_expire(a))
            )
