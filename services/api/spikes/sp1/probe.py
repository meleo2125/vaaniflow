"""Automated SP1 measurements against a running spike server, using synthetic (TTS) Hinglish speech.

NOT a replacement for speaking into the mic: the voice is Gemini TTS, so accent and noise are
unrealistic. It exists to get repeatable numbers (10-turn latency, barge-in path, parallel tools).

  uv run --env-file ../../.env python spikes/sp1/probe.py latency   # 10 turns, median first audio
  uv run --env-file ../../.env python spikes/sp1/probe.py numbers   # bees / pachchis / pachaas
  uv run --env-file ../../.env python spikes/sp1/probe.py parallel  # customer + product in one ask
  uv run --env-file ../../.env python spikes/sp1/probe.py barge     # interrupt mid-reply
Server must already be running on --url (default ws://localhost:8090/ws).
"""

from __future__ import annotations

import argparse
import asyncio
import audioop
import hashlib
import io
import json
import os
import statistics
import time
import wave
from pathlib import Path
from typing import Any

import websockets
from google import genai
from google.genai import types

OUT = Path(__file__).resolve().parent / "out" / "audio"
OUT.mkdir(parents=True, exist_ok=True)
CHUNK = 640  # samples = 40 ms at 16 kHz

LATENCY_PHRASES = [
    "Sharma ji ke yahan atta likhna hai",
    "Gupta ji ke yahan chawal chahiye",
    "Verma ji ka order likhna hai",
    "Khan bhai ke yahan Parle-G ka rate batao",
    "Patel ji ke yahan atta kitna hai",
    "Joshi ji ke liye namak likho",
    "Murugan anna ke yahan chawal likhna hai",
    "Sharma ji ke yahan Parle-G ka stock batao",
    "Gupta ji ka credit kitna hai",
    "Verma ji ke yahan chhota atta likhna hai",
]


def make_audio(text: str) -> bytes:
    """Hinglish text -> PCM16 16 kHz mono, cached under out/audio."""
    cache = OUT / (hashlib.sha1(text.encode()).hexdigest()[:12] + ".pcm")
    if cache.exists():
        return cache.read_bytes()
    client = genai.Client()
    model = os.environ.get("SP1_TTS_MODEL", "gemini-3.8-flash-tts")
    resp = client.models.generate_content(
        model=model,
        contents=text,
        config=types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Kore")
                )
            ),
        ),
    )
    part = resp.candidates[0].content.parts[0].inline_data
    data, rate = part.data, 24000
    if data[:4] == b"RIFF":
        with wave.open(io.BytesIO(data)) as w:
            rate, data = w.getframerate(), w.readframes(w.getnframes())
    pcm, _ = audioop.ratecv(data, 2, 1, rate, 16000, None)
    cache.write_bytes(pcm)
    return pcm


class Turn:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.first_audio_local: float | None = None
        self.last_audio_t = 0.0
        self.audio_bytes = 0
        self.flush_t: float | None = None


async def reader(ws: Any, t: Turn) -> None:
    async for m in ws:
        now = time.time() * 1000
        if isinstance(m, bytes):
            t.audio_bytes += len(m)
            t.last_audio_t = now
            if t.first_audio_local is None:
                t.first_audio_local = now
        else:
            ev = json.loads(m)
            ev["_at"] = now
            t.events.append(ev)
            if ev["type"] == "audio.flush" and t.flush_t is None:
                t.flush_t = now


async def send_speech(ws: Any, pcm: bytes) -> float:
    for i in range(0, len(pcm), CHUNK * 2):
        await ws.send(pcm[i : i + CHUNK * 2])
        await asyncio.sleep(0.04)
    end = time.time() * 1000
    await ws.send(json.dumps({"type": "speech_end", "client_ts": end, "last_voiced_ts": end}))
    return end


async def run_turn(ws: Any, t: Turn, pcm: bytes, *, barge: bytes | None = None) -> dict[str, Any]:
    t.first_audio_local, t.flush_t, t.audio_bytes, t.events = None, None, 0, []
    t0 = len(t.events)
    end = await send_speech(ws, pcm)
    silence = bytes(CHUNK * 2)
    barge_at: float | None = None
    started = time.time()
    while time.time() - started < 30:
        await ws.send(silence)
        await asyncio.sleep(0.04)
        now = time.time() * 1000
        if t.first_audio_local and barge and barge_at is None and now - t.first_audio_local > 1500:
            barge_at = now
            await send_speech(ws, barge)  # loud speech while the model is talking
        if t.first_audio_local and now - t.last_audio_t > 2500:
            break
    lat = next((e for e in t.events[t0:] if e["type"] == "latency"), None)
    return {
        "first_audio_ms": lat["first_audio_ms"] if lat else None,
        "first_audio_ms_local": round(t.first_audio_local - end) if t.first_audio_local else None,
        "audio_bytes": t.audio_bytes,
        "flush_after_barge_ms": round(t.flush_t - barge_at) if (t.flush_t and barge_at) else None,
        "user": "".join(e["text"] for e in t.events if e["type"] == "transcript.user"),
        "agent": "".join(e["text"] for e in t.events if e["type"] == "transcript.agent"),
        "tool_batches": [
            {"n": e["n_in_batch"], "names": e["names"], "args": e["args"]}
            for e in t.events
            if e["type"] == "tool.call"
        ],
        "errors": [e for e in t.events if e["type"] == "error"],
    }


async def text_turn(ws: Any, t: Turn, text: str) -> None:
    t.first_audio_local, t.flush_t, t.audio_bytes, t.events = None, None, 0, []
    await ws.send(json.dumps({"type": "text", "text": text}))
    started = time.time()
    while time.time() - started < 25:
        await asyncio.sleep(0.1)
        if t.first_audio_local and time.time() * 1000 - t.last_audio_t > 2500:
            break
    agent = "".join(e["text"] for e in t.events if e["type"] == "transcript.agent")
    print(
        json.dumps(
            {
                "text": text,
                "agent": agent,
                "audio_bytes": t.audio_bytes,
                "errors": [e for e in t.events if e["type"] == "error"],
            },
            ensure_ascii=False,
        )
    )


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["latency", "numbers", "parallel", "barge", "resume", "limit"])
    ap.add_argument("--url", default="ws://localhost:8090/ws")
    args = ap.parse_args()

    async with websockets.connect(args.url, max_size=None) as ws:
        t = Turn()
        rd = asyncio.create_task(reader(ws, t))
        await asyncio.sleep(2)  # let session.ready arrive
        print("ready:", [e for e in t.events if e["type"] == "session.ready"])
        results: list[dict[str, Any]] = []
        if args.mode == "latency":
            for p in LATENCY_PHRASES:
                r = await run_turn(ws, t, make_audio(p))
                print(json.dumps({"say": p, **r}, ensure_ascii=False))
                results.append(r)
            vals = [r["first_audio_ms"] for r in results if r["first_audio_ms"] is not None]
            print(
                f"\nfirst_audio_ms over {len(vals)} turns: median={statistics.median(vals)} "
                f"min={min(vals)} max={max(vals)} all={vals}"
                if vals
                else "no latency samples"
            )
        elif args.mode == "numbers":
            for p in [
                "Sharma ji ke yahan bees bag atta likhna hai",
                "Gupta ji ke yahan pachchis bag chawal chahiye",
                "Verma ji ke liye pachaas peti Parle-G likho",
            ]:
                r = await run_turn(ws, t, make_audio(p))
                print(json.dumps({"say": p, **r}, ensure_ascii=False))
        elif args.mode == "parallel":
            p = "Gupta ji ka credit kitna hai aur Parle-G ka rate kya hai"
            r = await run_turn(ws, t, make_audio(p))
            print(json.dumps({"say": p, **r}, ensure_ascii=False))
        elif args.mode == "resume":
            await text_turn(ws, t, "Sharma ji ke yahan atta likhna hai")
            await asyncio.sleep(3)  # let a session_resumption_update with a handle arrive
            await ws.send(json.dumps({"type": "resume"}))
            await asyncio.sleep(5)
            print("after resume, events:", [e["type"] for e in t.events[-4:]], flush=True)
            await text_turn(ws, t, "Maine abhi kaunse retailer ka naam liya tha?")
        elif args.mode == "limit":
            begin = time.time()
            silence = bytes(CHUNK * 2)
            seen = 0
            while time.time() - begin < 1500 and not rd.done():
                await ws.send(silence)
                await asyncio.sleep(0.04)
                while seen < len(t.events):
                    e = t.events[seen]
                    seen += 1
                    if e["type"] in ("error", "session.ready"):
                        print(f"[{time.time() - begin:.0f}s] {e}", flush=True)
            print(f"limit: ended after {time.time() - begin:.0f}s, reader_done={rd.done()}")
        else:
            r = await run_turn(
                ws,
                t,
                make_audio("Sharma ji ke yahan Parle-G ka stock batao"),  # cached from latency run
                barge=make_audio(
                    "Gupta ji ke yahan chawal chahiye"
                ),  # cached, speaks over the reply
            )
            print(json.dumps(r, ensure_ascii=False))
        rd.cancel()


asyncio.run(main())
