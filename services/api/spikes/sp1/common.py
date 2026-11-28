"""SP1 shared code (throwaway spike): tools, system prompt, logging, the Bridge to the browser."""

from __future__ import annotations

import asyncio
import functools
import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import WebSocket
from rapidfuzz import fuzz, utils

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]  # repo root (spikes/sp1 -> spikes -> api -> services -> root)
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
LOG_FILE = OUT / "sp1.jsonl"

CUSTOMERS = json.loads((ROOT / "seed" / "customers.json").read_text(encoding="utf-8"))
SKUS = json.loads((ROOT / "seed" / "skus.json").read_text(encoding="utf-8"))

SYSTEM_PROMPT = """You are a voice assistant for a field-sales rep at an FMCG distributor in India.
The rep speaks Hindi-English mixed (Hinglish). Reply in the language the rep just used, in at most
two short sentences. Say money as "rupaye".
- To identify a retailer call find_customer. To identify a product call find_sku.
- If the rep names both a retailer and a product in one sentence, call BOTH tools in the same turn.
- Never invent customer ids, prices or stock. Use only what the tools return.
- If a tool says needs_disambiguation is true, ask which one.
- When the rep says a quantity, repeat it back in words and digits ("bees, yaani 20").
This is a spike: do not create orders."""


def now_ms() -> float:
    return time.time() * 1000


def log(kind: str, **kw: Any) -> None:
    """One JSON line per event, to stdout and out/sp1.jsonl. Never log env or keys."""
    rec = {"t": round(now_ms()), "kind": kind, **kw}
    line = json.dumps(rec, ensure_ascii=False)
    print(line, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _fuzzy(query: str, rows: list[dict[str, Any]], id_key: str, extra: tuple[str, ...]) -> dict:
    candidates: list[tuple[str, dict[str, Any]]] = []
    for row in rows:
        for text in [row["name"], *row.get("aliases", [])]:
            candidates.append((text, row))
    best: dict[str, float] = {}
    for text, row in candidates:
        score = fuzz.WRatio(query, text, processor=utils.default_process) / 100
        best[row[id_key]] = max(best.get(row[id_key], 0.0), score)
    by_id = {r[id_key]: r for r in rows}
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)[:3]
    matches = [
        {id_key: rid, "name": by_id[rid]["name"], "score": round(s, 2)}
        | {k: by_id[rid].get(k) for k in extra}
        for rid, s in ranked
        if s >= 0.6
    ]
    ambiguous = len(matches) > 1 and matches[0]["score"] - matches[1]["score"] < 0.05
    return {"data": {"matches": matches, "needs_disambiguation": ambiguous}}


def _logged(fn):  # noqa: ANN001, ANN202
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict:
        t0 = time.perf_counter()
        result = fn(*args, **kwargs)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        log("tool_exec", name=fn.__name__, args=kwargs or list(args), ms=ms, result=result)
        return result

    return wrapper


@_logged
def find_customer(query: str) -> dict:
    """Resolve a spoken retailer name to a customer. Call this first. If needs_disambiguation is
    true, ask the rep which one.

    Args:
        query: The retailer name as spoken, e.g. 'Sharma ji'.
    """
    # on_route_today needs the rep's route, which the spike does not have: always None here.
    out = _fuzzy(query, CUSTOMERS, "customer_id", ("route",))
    for m in out["data"]["matches"]:
        m["on_route_today"] = None
    return out


@_logged
def find_sku(query: str) -> dict:
    """Resolve a spoken product to SKUs. Returns price and unit. If several match, ask the rep.

    Args:
        query: The product name as spoken, e.g. 'atta' or 'Parle-G'.
    """
    return _fuzzy(query, SKUS, "sku_id", ("unit", "price"))


TOOLS = {"find_customer": find_customer, "find_sku": find_sku}


def run_tool(name: str, args: dict[str, Any]) -> dict:
    fn = TOOLS.get(name)
    if fn is None:
        return {"ok": False, "code": "UNKNOWN_TOOL", "message": name}
    return fn(**(args or {}))


class Bridge:
    """Connects one browser websocket to a model session (ADK or raw SDK variant)."""

    def __init__(self, ws: WebSocket, variant: str, model: str) -> None:
        self.ws = ws
        self.variant = variant
        self.model = model
        # inq items: ("audio", bytes) | ("text", str) | ("resume", None) | ("stop", None)
        self.inq: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.speech_end_client: float | None = None
        self.speech_end_server: float | None = None
        self.last_voiced_client: float | None = None
        self.started = time.time()
        self.usage = {"prompt": 0, "response": 0, "total": 0}

    async def emit(self, **ev: Any) -> None:
        log("ws_out", **ev)
        await self.ws.send_text(json.dumps(ev, ensure_ascii=False))

    async def emit_audio(self, pcm: bytes) -> None:
        if self.speech_end_server is not None:
            t = now_ms()
            ev = {
                "type": "latency",
                "first_audio_ms": round(t - (self.speech_end_client or self.speech_end_server)),
                "first_audio_ms_server_clock": round(t - self.speech_end_server),
                "first_audio_ms_from_last_voiced": (
                    round(t - self.last_voiced_client) if self.last_voiced_client else None
                ),
            }
            self.speech_end_server = None
            await self.emit(**ev)
        await self.ws.send_bytes(pcm)

    async def flush(self) -> None:
        await self.emit(type="audio.flush")

    def add_usage(self, prompt: int | None, response: int | None, total: int | None) -> None:
        self.usage["prompt"] += prompt or 0
        self.usage["response"] += response or 0
        self.usage["total"] += total or 0
        log("usage", **self.usage, elapsed_s=round(time.time() - self.started, 1))

    def on_client_event(self, ev: dict[str, Any]) -> None:
        if ev.get("type") == "speech_end":
            self.speech_end_client = float(ev.get("client_ts") or now_ms())
            self.last_voiced_client = ev.get("last_voiced_ts")
            self.speech_end_server = now_ms()
        elif ev.get("type") == "text":
            self.inq.put_nowait(("text", ev["text"]))
        elif ev.get("type") == "resume":
            self.inq.put_nowait(("resume", None))
        elif ev.get("type") == "stop":
            self.inq.put_nowait(("stop", None))


def env_model() -> str:
    model = os.environ.get("LIVE_MODEL", "").strip()
    if not model:
        raise SystemExit("LIVE_MODEL is not set (run list_models.py first, then set it in .env)")
    return model
