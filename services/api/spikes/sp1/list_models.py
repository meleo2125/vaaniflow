"""List Live-capable models visible to this key/project, then try the candidates in order.

Run from services/api:  uv run --env-file ../../.env python spikes/sp1/list_models.py
Prints model ids and OK/FAIL only. Never prints keys.
"""

from __future__ import annotations

import asyncio
import os
import sys

from google import genai
from google.genai import types

CANDIDATES = [
    "gemini-3.1-flash-live-preview",
    "gemini-3.8-live",
    "gemini-live-2.5-flash-native-audio",
    "gemini-2.5-flash-native-audio-preview-12-2025",
    "gemini-3.8-live-extended-thinking",
]


def live_capable(client: genai.Client) -> list[str]:
    out = []
    for m in client.models.list():
        actions = [a.lower() for a in (m.supported_actions or [])]
        name = (m.name or "").removeprefix("models/")
        if any("bidi" in a for a in actions) or "live" in name or "native-audio" in name:
            out.append(f"{name}  actions={m.supported_actions}")
    return sorted(out)


async def try_model(client: genai.Client, model: str) -> str:
    cfg = types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO])
    try:
        async with asyncio.timeout(25):
            async with client.aio.live.connect(model=model, config=cfg) as s:
                await s.send_realtime_input(text="Namaste, ek chhota sa jawab do.")
                audio = 0
                async for msg in s.receive():
                    sc = msg.server_content
                    if sc and sc.model_turn:
                        for p in sc.model_turn.parts or []:
                            if p.inline_data and p.inline_data.data:
                                audio += len(p.inline_data.data)
                    if sc and sc.turn_complete:
                        break
                return f"OK audio_bytes={audio}"
    except Exception as exc:  # noqa: BLE001
        return f"FAIL {type(exc).__name__}: {str(exc)[:160]}"


async def main() -> None:
    vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").upper() == "TRUE"
    client = genai.Client()
    print(
        f"backend={'vertex' if vertex else 'ai-studio'} "
        f"location={os.environ.get('GOOGLE_CLOUD_LOCATION', '-') if vertex else '-'}"
    )
    print("== Live-capable models visible:")
    try:
        for line in live_capable(client):
            print("  ", line)
    except Exception as exc:  # noqa: BLE001
        print(f"   models.list failed: {type(exc).__name__}: {str(exc)[:160]}")
    only = sys.argv[1:] or CANDIDATES
    print("== Connect test (text in, audio out):")
    for model in only:
        print(f"   {model}: {await try_model(client, model)}")


asyncio.run(main())
