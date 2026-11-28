"""Run the SP3 probes from the device whose network path you want to measure."""

import argparse
import asyncio
import getpass
import json
import math
import os
import struct
import sys
from datetime import UTC, datetime
from time import perf_counter
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

FRAME_BYTES = 640
INTERVAL = 0.020
ECHOES = 100
HOLD_SECONDS = 600


def frame(index: int) -> bytes:
    return struct.pack("!I", index).ljust(FRAME_BYTES, b"\0")


def failure(exc: Exception) -> dict[str, object]:
    result: dict[str, object] = {"error": type(exc).__name__}
    if isinstance(exc, ConnectionClosed):
        result["received_close_code"] = exc.rcvd.code if exc.rcvd else None
        result["sent_close_code"] = exc.sent.code if exc.sent else None
    elif isinstance(exc, InvalidStatus):
        result["http_status"] = exc.response.status_code
    elif isinstance(exc, httpx.HTTPStatusError):
        result["http_status"] = exc.response.status_code
    return result


def report(probe: str, **data: object) -> None:
    print(
        json.dumps({"probe": probe, "timestamp": datetime.now(UTC).isoformat(), **data}),
        flush=True,
    )


async def round_trips(ws: ClientConnection) -> list[float]:
    samples = []
    for index in range(ECHOES):
        payload = frame(index)
        started = perf_counter()
        await ws.send(payload)
        echoed = await asyncio.wait_for(ws.recv(), 10)
        if echoed != payload:
            raise ValueError("echo_mismatch")
        samples.append((perf_counter() - started) * 1000)
    return sorted(samples)


async def hold(ws_url: str, headers: dict[str, str]) -> bool:
    started = perf_counter()
    sent = received = 0
    max_send_lag = 0.0
    total = round(HOLD_SECONDS / INTERVAL)

    async def send_frames() -> None:
        nonlocal sent, max_send_lag
        for index in range(total):
            due = started + index * INTERVAL
            await asyncio.sleep(max(0, due - perf_counter()))
            max_send_lag = max(max_send_lag, perf_counter() - due)
            await ws.send(frame(index))
            sent += 1

    async def receive_frames() -> None:
        nonlocal received
        for index in range(total):
            if await asyncio.wait_for(ws.recv(), 10) != frame(index):
                raise ValueError("echo_mismatch")
            received += 1

    result: dict[str, object] = {}
    try:
        async with connect(ws_url, additional_headers=headers, compression=None) as ws:
            started = perf_counter()
            report("hold_started", duration_s=HOLD_SECONDS, frames=total)
            sender = asyncio.create_task(send_frames())
            receiver = asyncio.create_task(receive_frames())
            try:
                async with asyncio.timeout(HOLD_SECONDS + 10):
                    await asyncio.gather(sender, receiver)
                    await asyncio.sleep(max(0, started + HOLD_SECONDS - perf_counter()))
                    # Verify that the peer still answers after the full hold interval.
                    pong = await ws.ping()
                    await asyncio.wait_for(pong, 5)
            finally:
                sender.cancel()
                receiver.cancel()
                await asyncio.gather(sender, receiver, return_exceptions=True)
    except asyncio.CancelledError:
        result = {"error": "interrupted"}
        raise
    except Exception as exc:
        result = failure(exc)
    finally:
        report(
            "hold",
            stayed_up=not result,
            elapsed_s=round(perf_counter() - started, 2),
            sent=sent,
            received=received,
            max_send_lag_ms=round(max_send_lag * 1000, 2),
            **result,
        )
    return not result


async def run(base_url: str, mode: str, token: str) -> bool:
    scheme = "wss" if base_url.startswith("https://") else "ws"
    ws_base = scheme + "://" + base_url.split("://", 1)[1]
    headers = {"X-Demo-Token": token}
    if mode == "echo":
        url = ws_base + "/ws/echo"
        async with connect(url, additional_headers=headers, compression=None) as ws:
            samples = await round_trips(ws)
        report(
            "echo",
            samples=len(samples),
            p50_ms=round(samples[math.ceil(0.50 * len(samples)) - 1], 2),
            p95_ms=round(samples[math.ceil(0.95 * len(samples)) - 1], 2),
        )
        return await hold(url, headers)

    if mode == "live":
        async with connect(ws_base + "/ws/live-probe", additional_headers=headers) as ws:
            result = json.loads(await asyncio.wait_for(ws.recv(), 35))
        report(mode, **result)
        return "error" not in result

    endpoint = "/health" if mode == "health" else "/probe/firestore"
    async with httpx.AsyncClient(timeout=230, trust_env=False) as client:
        started = perf_counter()
        response = await client.get(
            base_url + endpoint, headers=headers if mode != "health" else {}
        )
        elapsed_ms = round((perf_counter() - started) * 1000, 2)
    if not response.is_success:
        diagnostic: dict[str, object] = {}
        if mode == "firestore" and response.status_code == 502:
            try:
                body = response.json()
            except ValueError:
                body = {}
            if isinstance(body, dict):
                diagnostic["cleanup_failed"] = body.get("cleanup_failed") is True
                error = body.get("error")
                if isinstance(error, dict) and error.get("stage") in ("client", "write", "read"):
                    diagnostic["stage"] = error["stage"]
        report(mode, http_status=response.status_code, **diagnostic)
        return False
    report(mode, request_ms=elapsed_ms, **response.json())
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", help="HTTPS Cloud Run service URL or a loopback HTTP URL")
    parser.add_argument("--probe", choices=("echo", "health", "live", "firestore"), default="echo")
    args = parser.parse_args()
    target = urlsplit(args.base_url)
    allowed_scheme = target.scheme == "https" or (
        target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if (
        not allowed_scheme
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or target.path not in ("", "/")
    ):
        parser.error("provide a base URL without credentials, path, query or fragment")
    token = ""
    if args.probe != "health":
        token = os.environ.get("DEMO_TOKEN", "")
        if not token and sys.stdin.isatty():
            token = getpass.getpass("Demo token: ")
        if not token:
            parser.error("DEMO_TOKEN is required")
    try:
        return 0 if asyncio.run(run(args.base_url.rstrip("/"), args.probe, token)) else 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        report(args.probe, **failure(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
