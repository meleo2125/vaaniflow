"""Raw Gemini Live adapter for typed turns."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

from google import genai
from google.genai import types

from app.packs import ActionPack

IMPLEMENTED_TOOLS = frozenset(
    {
        "find_customer",
        "find_sku",
        "upsert_draft",
        "edit_draft_line",
        "validate_draft",
        "readback",
        "confirm_order",
        "undo_order",
    }
)


class LiveSession(Protocol):
    async def send_realtime_input(self, *, text: str) -> None: ...
    async def send_tool_response(
        self, *, function_responses: list[types.FunctionResponse]
    ) -> None: ...
    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


def live_config(pack: ActionPack, prompt: str) -> types.LiveConnectConfig:
    declarations = [
        types.FunctionDeclaration(
            name=declaration.name,
            description=declaration.description,
            parameters_json_schema=declaration.parameters,
        )
        for name, declaration in pack.tools.items()
        if name in IMPLEMENTED_TOOLS
    ]
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=prompt,
        tools=[types.Tool(function_declarations=declarations)],
    )


@asynccontextmanager
async def open_live(model: str, pack: ActionPack, prompt: str) -> AsyncIterator[LiveSession]:
    async with genai.Client().aio as client:
        async with client.live.connect(model=model, config=live_config(pack, prompt)) as session:
            yield session
