import threading
import time

import pytest

from app.engine.trace import TraceWriter


class Recorder:
    def __init__(self, *, block: threading.Event | None = None, fail_on: str | None = None):
        self.names: list[str] = []
        self.block = block
        self.fail_on = fail_on

    def __call__(self, session_id, kind, actor, name, status, latency_ms, detail) -> str:
        if self.block is not None:
            self.block.wait(5)
        if name == self.fail_on:
            raise RuntimeError("firestore unavailable")
        self.names.append(name)
        return name


def write(writer: TraceWriter, name: str) -> str:
    return writer.emit("s", "tool_call", "agent", name, "ok", 0, {})


def test_emit_returns_before_the_sink_finishes_and_flush_waits() -> None:
    gate = threading.Event()
    sink = Recorder(block=gate)
    writer = TraceWriter(sink)
    started = time.monotonic()
    for name in ("a", "b", "c"):
        write(writer, name)
    assert time.monotonic() - started < 0.5
    assert sink.names == []
    gate.set()
    assert writer.flush(timeout=5)
    assert sink.names == ["a", "b", "c"]
    writer.close()


def test_a_failing_write_is_dropped_and_later_events_still_land(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sink = Recorder(fail_on="bad")
    writer = TraceWriter(sink)
    for name in ("a", "bad", "c"):
        write(writer, name)
    assert writer.flush(timeout=5)
    assert sink.names == ["a", "c"]
    assert writer.dropped == 1
    assert "firestore unavailable" not in caplog.text  # no detail from the error is logged
    writer.close()


def test_close_drains_the_queue_and_later_events_are_dropped_not_raised() -> None:
    sink = Recorder()
    writer = TraceWriter(sink)
    write(writer, "a")
    writer.close()
    assert sink.names == ["a"]
    write(writer, "late")
    assert sink.names == ["a"]
    assert writer.dropped == 1
