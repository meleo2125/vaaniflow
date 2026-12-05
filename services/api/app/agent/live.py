"""Raw Gemini Live adapter for typed and voice sessions."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

from google import genai
from google.genai import types

from app.packs import ActionPack

LEGACY_TOOLS = frozenset(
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
SLATE_TOOLS = frozenset({"update_order", "request_approval", "confirm_order", "undo_order"})


def order_tool() -> str:
    """`slate` (default) sends small patches; `legacy` restores find/upsert/validate/readback;
    `mcp` gives the model the pack's MCP tools and calls them through the MCP server."""
    tool = os.getenv("ORDER_TOOL")
    return tool if tool in ("legacy", "mcp") else "slate"


def data_tools_on() -> bool:
    """D-94: the two general data tools instead of the four narrow read tools. Off by default."""
    return os.getenv("DATA_TOOLS", "").lower() in ("on", "1", "true")


def model_tools(pack: ActionPack) -> frozenset[str]:
    """The order tools plus the read-only tools the pack lists."""
    if order_tool() == "mcp":
        return frozenset(pack.access)
    base = LEGACY_TOOLS if order_tool() == "legacy" else SLATE_TOOLS
    if data_tools_on() and pack.data_tools:
        return base | frozenset(pack.data_tools)
    return base | frozenset(pack.read_tools)


class LiveSession(Protocol):
    async def send_client_content(self, *, turns: types.Content, turn_complete: bool) -> None: ...
    async def send_realtime_input(self, *, audio: types.Blob) -> None: ...
    async def send_tool_response(
        self, *, function_responses: list[types.FunctionResponse]
    ) -> None: ...
    def receive(self) -> AsyncIterator[types.LiveServerMessage]: ...


async def _tool_follow_up(live: LiveSession) -> AsyncIterator[types.LiveServerMessage]:
    stream = live.receive()
    try:
        first = await asyncio.wait_for(anext(stream, None), timeout=5)
    except TimeoutError:
        return
    if first is not None:
        yield first
        async for message in stream:
            yield message


async def receive_typed_turn(live: LiveSession) -> AsyncIterator[types.LiveServerMessage]:
    """Drain the follow-up when a completion frame divides a tool turn."""
    stream = live.receive()
    while True:
        awaiting_reply = False
        async for message in stream:
            content = message.server_content
            if message.tool_call and message.tool_call.function_calls:
                awaiting_reply = True
            if content and (
                (content.output_transcription and content.output_transcription.text)
                or (
                    content.model_turn
                    and any(
                        part.text and not part.thought for part in content.model_turn.parts or []
                    )
                )
                or content.turn_complete_reason
                not in (
                    None,
                    types.TurnCompleteReason.TURN_COMPLETE_REASON_UNSPECIFIED,
                )
            ):
                awaiting_reply = False
            yield message
        if not awaiting_reply:
            return
        stream = _tool_follow_up(live)


def live_config(
    pack: ActionPack,
    prompt: str,
    *,
    voice: bool = False,
) -> types.LiveConnectConfig:
    declarations = [
        types.FunctionDeclaration(
            name=declaration.name,
            description=declaration.description,
            parameters_json_schema=declaration.parameters,
        )
        for name, declaration in pack.tools.items()
        if name in model_tools(pack)
    ]
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=(
            types.AudioTranscriptionConfig(
                language_codes=["hi-IN", "en-IN", "ta-IN"],
                mode=types.AudioTranscriptionConfigMode.VERBATIM,
            )
            if voice
            else None
        ),
        realtime_input_config=(
            types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    silence_duration_ms=700,
                ),
            )
            if voice
            else None
        ),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=prompt,
        tools=[types.Tool(function_declarations=declarations)],
    )


def live_http_options() -> types.HttpOptions | None:
    """AI Studio needs the beta API version. Vertex AI picks its own."""
    vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in {"1", "true"}
    return None if vertex else types.HttpOptions(api_version="v1beta")


@asynccontextmanager
async def open_live(
    model: str,
    pack: ActionPack,
    prompt: str,
    *,
    voice: bool = False,
) -> AsyncIterator[LiveSession]:
    async with genai.Client(http_options=live_http_options()).aio as client:
        async with client.live.connect(
            model=model, config=live_config(pack, prompt, voice=voice)
        ) as session:
            yield session
