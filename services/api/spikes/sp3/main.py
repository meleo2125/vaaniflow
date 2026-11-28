"""Standalone Cloud Run connectivity and latency probes."""

import asyncio
import logging
import math
import os
import secrets
from functools import lru_cache
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from google import genai
from google.cloud.firestore import AsyncClient
from google.genai import errors, types
from starlette.requests import HTTPConnection

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
INSTANCE_ID = uuid4().hex
STARTED = perf_counter()
SCRATCH_COLLECTION = "sp3_scratch"
OPERATIONS = 20


def authorized(connection: HTTPConnection, browser_token: str = "") -> bool:
    expected = os.environ.get("DEMO_TOKEN", "")
    supplied = connection.headers.get("x-demo-token") or browser_token
    if not supplied and "K_SERVICE" not in os.environ:
        supplied = connection.query_params.get("token", "")
    return bool(expected) and secrets.compare_digest(expected.encode(), supplied.encode())


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "instance": INSTANCE_ID,
            "uptime_ms": round((perf_counter() - STARTED) * 1000, 1),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.websocket("/ws/echo")
async def echo(ws: WebSocket) -> None:
    protocols = ws.scope.get("subprotocols", [])
    browser_token = next(
        (protocol.removeprefix("sp3.") for protocol in protocols if protocol.startswith("sp3.")),
        "",
    )
    if not authorized(ws, browser_token if "sp3" in protocols else ""):
        await ws.close(code=1008)
        return
    await ws.accept(subprotocol="sp3" if "sp3" in protocols else None)
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            frame = message.get("bytes")
            if frame is None:
                await ws.close(code=1003)
                return
            await ws.send_bytes(frame)
    except (WebSocketDisconnect, OSError):
        return


async def first_audio(api_key: str, model: str) -> dict[str, float] | None:
    setup_started = perf_counter()
    config = types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO])
    async with (
        asyncio.timeout(25),
        genai.Client(api_key=api_key, vertexai=False).aio as client,
        client.live.connect(model=model, config=config) as session,
    ):
        turn_started = perf_counter()
        await session.send_realtime_input(text="Say hello in one short sentence.")
        async for message in session.receive():
            content = message.server_content
            if content is None or content.model_turn is None:
                continue
            for part in content.model_turn.parts or []:
                blob = part.inline_data
                if blob and blob.data and (blob.mime_type or "").startswith("audio/"):
                    return {
                        "session_setup_ms": round((turn_started - setup_started) * 1000, 1),
                        "first_audio_ms": round((perf_counter() - turn_started) * 1000, 1),
                    }
    return None


@app.websocket("/ws/live-probe")
async def live_probe(ws: WebSocket) -> None:
    if not authorized(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    api_key = os.environ.get("GOOGLE_API_KEY")
    model = os.environ.get("LIVE_MODEL")
    if not api_key or not model:
        await ws.send_json({"error": "live_configuration_missing"})
        await ws.close(code=1011)
        return
    try:
        result = await first_audio(api_key, model)
        if result is None:
            result = {"error": "live_no_audio"}
    except TimeoutError:
        result = {"error": "live_timeout"}
    except errors.APIError as exc:
        result = {"error": "live_upstream_failed", "kind": type(exc).__name__}
        if isinstance(exc.code, int):
            result["upstream_code"] = exc.code
    except Exception as exc:
        result = {"error": "live_upstream_failed", "kind": type(exc).__name__}
    try:
        await ws.send_json(result)
        await ws.close(code=1011 if "error" in result else 1000)
    except (WebSocketDisconnect, OSError):
        return


def latency(values: list[float]) -> dict[str, float]:
    values = sorted(values)
    return {f"p{p}_ms": round(values[math.ceil(p * len(values) / 100) - 1], 2) for p in (50, 95)}


@lru_cache(maxsize=1)
def firestore_client() -> AsyncClient:
    return AsyncClient()


@app.get("/probe/firestore")
async def firestore_probe(request: Request) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if not authorized(request):
        return JSONResponse({"error": "forbidden"}, status_code=403, headers=headers)

    writes: list[float] = []
    reads: list[float] = []
    error = None
    cleanup_failed = False
    stage = "client"
    try:
        client = firestore_client()
        run_id = uuid4().hex
        docs = []
        try:
            stage = "write"
            for index in range(OPERATIONS):
                doc = client.collection(SCRATCH_COLLECTION).document(f"{run_id}-{index}")
                docs.append(doc)
                started = perf_counter()
                await doc.set({"synthetic_index": index}, retry=None, timeout=5)
                writes.append((perf_counter() - started) * 1000)
            stage = "read"
            for index, doc in enumerate(docs):
                started = perf_counter()
                snapshot = await doc.get(retry=None, timeout=5)
                reads.append((perf_counter() - started) * 1000)
                if snapshot.to_dict() != {"synthetic_index": index}:
                    raise ValueError("scratch_read_mismatch")
        finally:
            try:
                if docs:
                    batch = client.batch()
                    for doc in docs:
                        batch.delete(doc)
                    async with asyncio.timeout(15):
                        await batch.commit(timeout=5)
            except Exception:
                cleanup_failed = True
    except Exception as exc:
        error = {"stage": stage, "kind": type(exc).__name__}
    if error or cleanup_failed:
        return JSONResponse(
            {"error": error, "cleanup_failed": cleanup_failed},
            status_code=502,
            headers=headers,
        )
    return JSONResponse(
        {"samples": OPERATIONS, "write": latency(writes), "read": latency(reads)},
        headers=headers,
    )


if __name__ == "__main__":
    import uvicorn

    # Only fixed error codes and exception class names leave the process.
    logging.disable(logging.CRITICAL)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        access_log=False,
        ws_per_message_deflate=False,
    )
