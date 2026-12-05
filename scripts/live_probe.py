"""One short Gemini Live text turn through the real session config; reports timings.

Backend follows the environment: GOOGLE_GENAI_USE_VERTEXAI=true with GOOGLE_CLOUD_PROJECT and
GOOGLE_CLOUD_LOCATION uses Vertex AI (Application Default Credentials); otherwise AI Studio
with GOOGLE_API_KEY. LIVE_MODEL names the model. Credentials and project IDs are not printed.
Run from services/api:  uv run python ../../scripts/live_probe.py
"""

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from time import perf_counter
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

from google.genai import types  # noqa: E402

from app.agent.live import open_live  # noqa: E402
from app.packs import load_pack  # noqa: E402

PROMPT = "Reply in one short Hindi sentence."
TURN = "Namaste, kya aap sun sakte hain?"


async def measure(connect: AbstractAsyncContextManager[Any], timeout: float = 30) -> dict:
    """Setup time, then time from sending text to the first audio chunk."""
    started = perf_counter()
    async with connect as live:
        result: dict = {"setup_ms": round((perf_counter() - started) * 1000, 1)}
        sent = perf_counter()
        await live.send_client_content(
            turns=types.Content(role="user", parts=[types.Part(text=TURN)]), turn_complete=True
        )

        async def first_audio() -> None:
            stream: AsyncIterator[types.LiveServerMessage] = live.receive()
            async for message in stream:
                content = message.server_content
                if content and content.model_turn:
                    for part in content.model_turn.parts or []:
                        if part.inline_data and part.inline_data.data:
                            result["first_audio_ms"] = round((perf_counter() - sent) * 1000, 1)
                            return

        await asyncio.wait_for(first_audio(), timeout)
        return result


async def main() -> int:
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in {"1", "true"}
    report: dict = {
        "backend": "vertex" if vertex else "ai_studio",
        "location": os.getenv("GOOGLE_CLOUD_LOCATION") if vertex else None,
        "model": os.getenv("LIVE_MODEL"),
    }
    model = os.getenv("LIVE_MODEL")
    if not model:
        print(json.dumps({**report, "ok": False, "error": "LIVE_MODEL is not set"}))
        return 2
    try:
        report |= await measure(open_live(model, load_pack("distributor_orders"), PROMPT))
    except Exception as exc:  # report the failure class and message, never credentials
        print(json.dumps({**report, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]}))
        return 1
    print(json.dumps({**report, "ok": "first_audio_ms" in report}))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
