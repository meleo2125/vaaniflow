"""Typed-session check against a deployed gateway; the draft is read back but never confirmed.

DEMO_TOKEN comes from the environment (type it at a hidden prompt: `read -rs DEMO_TOKEN; export
DEMO_TOKEN`). Prints each server event's type and text, and the time from sending the order to the
read-back. Run from services/api:  uv run python ../../scripts/cloud_check.py https://<service-url>
"""

import asyncio
import json
import os
import sys
from time import perf_counter
from uuid import uuid4

import websockets

ORDER = "Sharma ji 5 bag 10 kilo atta"


async def main(url: str) -> int:
    token = os.getenv("DEMO_TOKEN")
    if not token:
        print("Set DEMO_TOKEN first")
        return 2
    ws_url = url.replace("https://", "wss://", 1).rstrip("/")
    query = f"session_id={uuid4()}&rep_id=R-01&pack=distributor_orders"
    async with websockets.connect(
        f"{ws_url}/ws/rep?{query}",
        subprotocols=["vaaniflow", f"vaaniflow.{token}"],
        open_timeout=30,
    ) as ws:
        await ws.send(json.dumps({"type": "start", "pack": "distributor_orders", "rep_id": "R-01"}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), 30))
        print("ready:", ready.get("type"), ready.get("model"))
        if ready.get("type") != "session.ready":
            print(ready)
            return 1
        sent = perf_counter()
        await ws.send(json.dumps({"type": "text", "text": ORDER}))
        readback = None
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 60))
            text = event.get("text", "")
            print(event.get("type"), text[:140])
            if "Confirm karun?" in text and readback is None:
                readback = round((perf_counter() - sent) * 1000)
            if event == {"type": "state", "value": "listening"}:
                break
        print(json.dumps({"readback_ms": readback, "ok": readback is not None}))
        return 0 if readback is not None else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1])))
