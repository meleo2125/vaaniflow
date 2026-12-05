"""Persist engine events for the session timeline."""

import logging
import os
import queue
import threading
from collections.abc import Callable
from functools import cache
from typing import Literal

from firebase_admin.firestore import SERVER_TIMESTAMP, Client

logger = logging.getLogger(__name__)

type TraceKind = Literal[
    "heard",
    "tool_call",
    "tool_result",
    "policy",
    "human_gate",
    "commit",
    "speak",
    "notify",
    "error",
]
type TraceActor = Literal["agent", "rule", "human", "system"]
type TraceStatus = Literal["ok", "warn", "gate", "error"]


@cache
def _client(project: str, _emulator_host: str | None) -> Client:
    # The SDK reads FIRESTORE_EMULATOR_HOST when it creates the client.
    return Client(project=project)


def emit(
    session_id: str,
    kind: TraceKind,
    actor: TraceActor,
    name: str,
    status: TraceStatus,
    latency_ms: int,
    detail: dict[str, object],
) -> str:
    """Write one event with a Firestore timestamp and return its document ID."""
    emulator_host = os.environ.get("FIRESTORE_EMULATOR_HOST")
    project = os.environ.get("GCP_PROJECT_ID") or ("demo-no-project" if emulator_host else None)
    if project is None:
        raise ValueError("Set GCP_PROJECT_ID or FIRESTORE_EMULATOR_HOST to emit trace events")

    event = _client(project, emulator_host).collection("trace_events").document()
    event.create(
        {
            "session_id": session_id,
            "ts": SERVER_TIMESTAMP,
            "kind": kind,
            "actor": actor,
            "name": name,
            "status": status,
            "latency_ms": latency_ms,
            "detail": detail,
        }
    )
    return event.id


type TraceSink = Callable[
    [str, TraceKind, TraceActor, str, TraceStatus, int, dict[str, object]], str
]


def best_effort(sink: TraceSink) -> TraceSink:
    """Log a failed trace write by type and drop it: it must never fail a tool or a commit."""

    def write(*event: object) -> str:
        try:
            return sink(*event)  # type: ignore[arg-type]
        except Exception as error:
            logger.warning("Trace write dropped (%s)", type(error).__name__)
            return ""

    return write  # type: ignore[return-value]


class TraceWriter:
    """Queue trace events and write them in order from one worker thread.

    `emit` never blocks on Firestore and never raises. A write that fails is counted in `dropped`.
    Call `flush` to wait for queued events and `close` at session end. After `close`, events are
    dropped (counted), not raised.
    """

    def __init__(self, sink: TraceSink = emit) -> None:
        self._sink = sink
        self._queue: queue.SimpleQueue[tuple | threading.Event | None] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._closed = False
        self.dropped = 0
        self._thread = threading.Thread(target=self._run, name="trace-writer", daemon=True)
        self._thread.start()

    def emit(
        self,
        session_id: str,
        kind: TraceKind,
        actor: TraceActor,
        name: str,
        status: TraceStatus,
        latency_ms: int,
        detail: dict[str, object],
    ) -> str:
        with self._lock:
            if self._closed:
                self.dropped += 1
            else:
                self._queue.put((session_id, kind, actor, name, status, latency_ms, detail))
        return ""

    def flush(self, timeout: float = 5.0) -> bool:
        marker = threading.Event()
        with self._lock:
            if self._closed:
                return True
            self._queue.put(marker)
        return marker.wait(timeout)

    def close(self, timeout: float = 5.0) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._queue.put(None)
        self._thread.join(timeout)

    def _run(self) -> None:
        while (item := self._queue.get()) is not None:
            if isinstance(item, threading.Event):
                item.set()
                continue
            try:
                self._sink(*item)
            except Exception as error:
                self.dropped += 1
                logger.warning("Trace write dropped (%s)", type(error).__name__)


TRACE_TEXT_LIMIT = 1000  # a spoken turn is far shorter; this only bounds a runaway reply


_PRIVATE = logging.getLogger("uvicorn.error")


def conversation_detail(text: str, *, speaker: str = "", **extra: object) -> dict[str, object]:
    """Trace detail for one spoken or typed turn (D-81). The words go in only while
    TRACE_CONVERSATION is true, because the demo rules let anyone read trace_events.
    With LOG_CONVERSATION true they go to the service log instead, which only people with
    access to the project can read (D-96)."""
    if os.getenv("LOG_CONVERSATION", "").lower() in {"1", "true"}:
        one_line = " ".join(text[:TRACE_TEXT_LIMIT].split())  # a typed new line cannot forge a line
        _PRIVATE.info("Conversation [%s]: %s", speaker or "?", one_line)
    detail: dict[str, object] = {"chars": len(text), **extra}
    if os.getenv("TRACE_CONVERSATION", "").lower() in {"1", "true"}:
        detail["text"] = text[:TRACE_TEXT_LIMIT]
    return detail
