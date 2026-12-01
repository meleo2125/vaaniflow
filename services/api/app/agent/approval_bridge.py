"""Carry owner approval decisions from the webhook thread to the live session."""

import asyncio
import os
from collections.abc import Callable

from firebase_admin.firestore import Client

from app.connectors import whatsapp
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


class ApprovalBridge:
    def __init__(self, loop: asyncio.AbstractEventLoop, client: Client) -> None:
        self.loop = loop
        self.client = client
        self.events: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        self.timers: dict[str, asyncio.TimerHandle] = {}

    def push(self, event: dict[str, object]) -> None:
        """Engine callback; may run on any thread."""
        self.loop.call_soon_threadsafe(self.events.put_nowait, event)

    def watch(self, approval_id: str) -> None:
        """Expire the approval after the owner's time limit if nobody has answered."""
        if approval_id in self.timers:
            return
        delay = approvals.TIMEOUT.total_seconds() + 1
        self.timers[approval_id] = self.loop.call_later(
            delay, lambda: asyncio.ensure_future(self._expire(approval_id))
        )

    async def _expire(self, approval_id: str) -> None:
        await asyncio.to_thread(approvals.expire_approval, approval_id, client=self.client)

    def close(self) -> None:
        for timer in self.timers.values():
            timer.cancel()
        self.timers.clear()
