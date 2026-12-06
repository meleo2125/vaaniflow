"""Stream a recorded WAV into the deployed voice gateway as a real rep would, and report what it did.

  uv run --with numpy --with websockets --with httpx python ../../scripts/replay.py order.wav \
      https://<service-url> [--keep-open "second.wav"]

Uses the public session token from /api/web-config (what a visitor's browser gets). Input is 16 kHz mono
PCM16 (see noise_mix.py). The script plays lead-in noise, the words, a 700 ms hangover, sends speech_end,
keeps streaming the file's tail (a microphone does not stop) and waits for the agent to finish.
Printed per turn: what the model heard (transcript.user), the draft it built, the agent's reply, and
first audio after speech_end. It reports; it does not judge.
"""

import argparse
import asyncio
import json
import math
import sys
import wave
from time import monotonic
from uuid import uuid4

import httpx
import numpy as np
import websockets

FRAME = 320  # 20 ms at 16 kHz
HANGOVER_MS = 700


def load(path: str) -> np.ndarray:
    with wave.open(path, "rb") as handle:
        if (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) != (16000, 1, 2):
            raise SystemExit(f"{path}: need 16 kHz mono PCM16")
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")


def levels(samples: np.ndarray) -> tuple[float, float]:
    """Noise floor and speech peak as 0..1 RMS values, like the browser's detector reports."""
    frames = samples[: len(samples) // FRAME * FRAME].reshape(-1, FRAME).astype(np.float64) / 32768
    rms = np.sqrt((frames**2).mean(axis=1))
    return float(max(np.percentile(rms, 10), 1e-5)), float(max(rms.max(), 1e-5))


async def turn(ws, samples: np.ndarray, label: str, timeout: float) -> dict:
    floor, peak = levels(samples)
    record = {"file": label, "heard": [], "agent": [], "draft": None, "first_audio_ms": None}
    frames = [samples[i : i + FRAME].tobytes() for i in range(0, len(samples) - FRAME + 1, FRAME)]
    speech_end_at: float | None = None
    await ws.send(
        json.dumps(
            {
                "type": "noise",
                "level_db": 20 * math.log10(floor),
                "snr_db": 20 * math.log10(max(peak, floor) / floor),
            }
        )
    )

    async def listen() -> None:
        nonlocal speech_end_at
        while True:
            message = await asyncio.wait_for(ws.recv(), timeout)
            if isinstance(message, bytes):
                if speech_end_at is not None and record["first_audio_ms"] is None:
                    record["first_audio_ms"] = round((monotonic() - speech_end_at) * 1000)
                continue
            event = json.loads(message)
            kind = event.get("type")
            if kind == "transcript.user" and event.get("final"):
                record["heard"].append(event.get("text"))
            elif kind == "transcript.agent" and event.get("final"):
                record["agent"].append(event.get("text"))
            elif kind == "draft.update":
                draft = event["draft"]
                record["draft"] = {
                    "customer": draft.get("customer_name") or draft.get("customer_id"),
                    "lines": [(row["sku_id"], row["qty"]) for row in draft.get("lines", [])],
                    "total": draft.get("total"),
                }
            elif kind == "error":
                record["error"] = event
                return
            elif event == {"type": "state", "value": "listening"} and speech_end_at is not None:
                return

    reader = asyncio.create_task(listen())
    started = monotonic()
    for index, chunk in enumerate(frames):
        await ws.send(chunk)
        if speech_end_at is None and index * 20 >= (len(frames) * 20 - 2000 + HANGOVER_MS):
            # speech ends 2 s before the file ends (noise_mix adds a 2 s tail); hangover then speech_end
            await ws.send(json.dumps({"type": "speech_end", "client_ts": int(monotonic() * 1000)}))
            speech_end_at = monotonic()
        await asyncio.sleep(max(0.0, started + (index + 1) * 0.02 - monotonic()))
    if speech_end_at is None:
        await ws.send(json.dumps({"type": "speech_end", "client_ts": int(monotonic() * 1000)}))
        speech_end_at = monotonic()
    silence = bytes(FRAME * 2)
    try:
        while not reader.done():
            await ws.send(silence)
            await asyncio.sleep(0.02)
    finally:
        reader.cancel()
    return record


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", nargs="+", help="one WAV per turn, in order")
    parser.add_argument("url")
    parser.add_argument("--timeout", type=float, default=45)
    args = parser.parse_args()
    base = args.url.rstrip("/")
    token = httpx.get(base + "/api/web-config", timeout=20).json()["sessionToken"]
    ws_url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    query = f"session_id={uuid4()}&rep_id=R-01&pack=distributor_orders"
    async with websockets.connect(
        f"{ws_url}/ws/rep?{query}",
        subprotocols=["vaaniflow", f"vaaniflow.{token}"],
        open_timeout=30,
    ) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "start",
                    "pack": "distributor_orders",
                    "rep_id": "R-01",
                    "device": "voice-preview",
                }
            )
        )
        ready = json.loads(await asyncio.wait_for(ws.recv(), 30))
        print(json.dumps({"session": ready.get("type")}))
        for path in args.wav:
            result = await turn(ws, load(path), path, args.timeout)
            print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
