import asyncio
import time
from types import SimpleNamespace

from google.genai import types

from app.agent.tools import dispatch_batch
from app.engine.confidence import SpeechEvidence


class SlowEngine:
    """Records the order in which tools start and finish; lookups sleep like a Firestore read."""

    def __init__(self) -> None:
        self.log: list[str] = []

    def _lookup(self, name: str, query: str):
        self.log.append(f"start {name}")
        time.sleep(0.3)
        self.log.append(f"end {name}")
        return SimpleNamespace(model_dump=lambda mode: {"ok": True, "name": name, "query": query})

    def find_customer(self, query: str):
        return self._lookup("find_customer", query)

    def find_sku(self, query: str):
        return self._lookup("find_sku", query)

    def validate_draft(self, *, evidence):
        self.log.append("validate")
        return SimpleNamespace(model_dump=lambda mode: {"ok": True, "name": "validate_draft"})


def call(call_id: str, name: str, **args: object) -> types.FunctionCall:
    return types.FunctionCall(id=call_id, name=name, args=args)


def test_lookups_in_one_batch_run_concurrently_and_keep_order() -> None:
    engine = SlowEngine()
    calls = [call("1", "find_customer", query="Sharma ji"), call("2", "find_sku", query="atta")]
    started = time.monotonic()
    results = asyncio.run(dispatch_batch(engine, calls, SpeechEvidence()))
    elapsed = time.monotonic() - started
    assert elapsed < 0.5
    assert [result["name"] for result in results] == ["find_customer", "find_sku"]
    assert engine.log[:2] == ["start find_customer", "start find_sku"]


def test_a_batch_with_a_state_changing_tool_runs_in_order() -> None:
    engine = SlowEngine()
    calls = [
        call("1", "find_customer", query="Sharma ji"),
        call("2", "validate_draft"),
        call("3", "find_sku", query="atta"),
    ]
    results = asyncio.run(dispatch_batch(engine, calls, SpeechEvidence()))
    assert [result["name"] for result in results] == [
        "find_customer",
        "validate_draft",
        "find_sku",
    ]
    assert engine.log == [
        "start find_customer",
        "end find_customer",
        "validate",
        "start find_sku",
        "end find_sku",
    ]
