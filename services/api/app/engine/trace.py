"""Persist engine events for the session timeline."""

import logging
import os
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
