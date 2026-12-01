"""The live probe reports setup time and time to first audio from a fake session."""

import asyncio
import importlib.util
from contextlib import asynccontextmanager
from pathlib import Path

from google.genai import types

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "live_probe.py"
spec = importlib.util.spec_from_file_location("live_probe", SCRIPT)
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class Fake:
    def __init__(self, audio: bool) -> None:
        self.audio, self.sent = audio, []

    async def send_client_content(self, *, turns: types.Content, turn_complete: bool) -> None:
        self.sent.append((turns.parts[0].text, turn_complete))

    async def receive(self):
        yield types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=False))
        if self.audio:
            part = types.Part(inline_data=types.Blob(data=b"\x00\x01", mime_type="audio/pcm"))
            yield types.LiveServerMessage(
                server_content=types.LiveServerContent(
                    model_turn=types.Content(role="model", parts=[part])
                )
            )
        else:
            await asyncio.sleep(5)


def connect(live: Fake):
    @asynccontextmanager
    async def context():
        yield live

    return context()


def test_reports_setup_and_first_audio() -> None:
    live = Fake(audio=True)
    result = asyncio.run(probe.measure(connect(live)))
    assert set(result) == {"setup_ms", "first_audio_ms"}
    assert live.sent == [(probe.TURN, True)]


def test_no_audio_times_out_instead_of_passing() -> None:
    try:
        asyncio.run(probe.measure(connect(Fake(audio=False)), timeout=0.1))
    except TimeoutError:
        return
    raise AssertionError("a session with no audio must not report success")
