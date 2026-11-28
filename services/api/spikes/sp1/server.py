"""SP1 spike gateway: one websocket + one HTML page. Throwaway.

Run from services/api (env comes from .env via uv, never printed):
  SP1_VARIANT=adk uv run --env-file ../../.env uvicorn server:app --app-dir spikes/sp1 --port 8090
  SP1_VARIANT=raw ...same...
Open http://localhost:8090 (localhost counts as a secure context, so the mic works).
"""

from __future__ import annotations

import asyncio
import json
import os
import time

import variant_adk
import variant_raw
from common import HERE, Bridge, env_model, log
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

VARIANT = os.environ.get("SP1_VARIANT", "adk")
app = FastAPI(title="VaaniFlow SP1 spike")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(HERE / "index.html")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "variant": VARIANT, "model": os.environ.get("LIVE_MODEL", "")}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    b = Bridge(ws, VARIANT, env_model())
    runner = variant_adk.run if VARIANT == "adk" else variant_raw.run

    async def run_model() -> None:
        try:
            await runner(b)
        except Exception as exc:  # noqa: BLE001 - spike: surface everything to the page
            log("model_error", type=type(exc).__name__, message=str(exc)[:500])
            await b.emit(type="error", code=type(exc).__name__, message=str(exc)[:500])

    task = asyncio.create_task(run_model())
    log("ws_open", variant=VARIANT, model=b.model)
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                b.inq.put_nowait(("audio", msg["bytes"]))
            elif msg.get("text") is not None:
                ev = json.loads(msg["text"])
                if ev.get("type") in ("speech_end", "text", "resume", "stop"):
                    log("ws_in", **{k: v for k, v in ev.items()})
                b.on_client_event(ev)
    except WebSocketDisconnect:
        pass
    finally:
        b.inq.put_nowait(("stop", None))
        task.cancel()
        log("ws_close", elapsed_s=round(time.time() - b.started, 1))
