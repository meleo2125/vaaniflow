"""D-100: a tool that raises ends neither the session nor the claim guard; the model is told the
outcome is unknown and the trace says so."""

from types import SimpleNamespace

from google.genai import types

from app.agent.tools import dispatch
from app.engine.confidence import SpeechEvidence


class BrokenEngine:
    def __init__(self) -> None:
        self.session_id = "s-1"
        self.traces: list[tuple] = []

    def emit_trace(self, *args: object) -> None:
        self.traces.append(args)

    def confirm_order(self, args: dict) -> SimpleNamespace:
        raise RuntimeError("firestore unavailable: private detail 10.1.2.3")

    def find_sku(self, query: str) -> SimpleNamespace:
        raise ConnectionError("read timed out")


def run(name: str, **args: object) -> tuple[dict, BrokenEngine]:
    engine = BrokenEngine()
    result = dispatch(engine, types.FunctionCall(name=name, args=args), SpeechEvidence())  # type: ignore[arg-type]
    return result, engine


def test_a_failing_confirm_comes_back_as_unknown_outcome() -> None:
    result, engine = run("confirm_order", rep_confirmed=True)
    assert result["ok"] is False and result["code"] == "INTERNAL_ERROR"
    hint = result["data"]["next"].lower()
    assert "do not say" in hint and "placed" in hint
    assert "10.1.2.3" not in str(result)  # no internal detail reaches the model
    kind, _, name, status = engine.traces[-1][1:5]
    assert (kind, name, status) == ("error", "confirm_order", "error")


def test_a_failing_lookup_is_a_plain_failure_too() -> None:
    result, engine = run("find_sku", query="atta")
    assert result["ok"] is False and result["code"] == "INTERNAL_ERROR"
    assert engine.traces and engine.traces[-1][1] == "error"
