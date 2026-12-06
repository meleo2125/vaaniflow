"""D-95: limits for sessions opened with the public session token.

The page on the public URL carries a token any visitor can read, so it opens only rep sessions
and is limited here: a few at once (and only two for one address), a few starts per minute for
each address, a short wait for the start message, and a time limit.
Holders of DEMO_TOKEN (the team, the scripts) are not limited. The counters live in this process,
which is right while the service runs one instance (docs/DEPLOY.md).
"""

import os
from collections import deque
from collections.abc import Callable
from time import monotonic

WINDOW_SECONDS = 60.0
MAX_TRACKED_ADDRESSES = 1000


def _setting(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if value >= 0 else default


def max_sessions() -> int:
    return _setting("PUBLIC_MAX_SESSIONS", 3)


def starts_per_minute() -> int:
    return _setting("PUBLIC_STARTS_PER_MINUTE", 5)


def session_seconds() -> int:
    return _setting("PUBLIC_SESSION_SECONDS", 600) or 600


def sessions_per_address() -> int:
    return _setting("PUBLIC_SESSIONS_PER_ADDRESS", 2)


def start_seconds() -> int:
    """How long a public socket may stay silent before it says `start` (D-100)."""
    return _setting("PUBLIC_START_SECONDS", 15) or 15


class PublicSessionLimits:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._open = 0
        self._by_address: dict[str, int] = {}
        self._starts: dict[str, deque[float]] = {}

    def admit(self, address: str) -> str | None:
        """None and the session is counted, or the reason to turn this one away."""
        now = self._clock()
        recent = self._starts.get(address, deque())
        while recent and now - recent[0] >= WINDOW_SECONDS:
            recent.popleft()
        if self._open >= max_sessions():
            return "The demo is busy right now. Try again in a minute."
        if self._by_address.get(address, 0) >= sessions_per_address():
            return "This address already has demo sessions open. Close one and try again."
        if len(recent) >= starts_per_minute():
            return "Too many sessions started from this address. Try again in a minute."
        recent.append(now)
        self._starts[address] = recent
        if len(self._starts) > MAX_TRACKED_ADDRESSES:
            self._forget_idle(now)
        self._open += 1
        self._by_address[address] = self._by_address.get(address, 0) + 1
        return None

    def release(self, address: str) -> None:
        self._open = max(0, self._open - 1)
        left = self._by_address.get(address, 0) - 1
        if left > 0:
            self._by_address[address] = left
        else:
            self._by_address.pop(address, None)

    def _forget_idle(self, now: float) -> None:
        for address in [
            key
            for key, stamps in self._starts.items()
            if not stamps or now - stamps[-1] >= WINDOW_SECONDS
        ]:
            del self._starts[address]


LIMITS = PublicSessionLimits()
