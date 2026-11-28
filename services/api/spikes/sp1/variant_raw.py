"""Variant (b): raw google-genai Live client. Client picks AI Studio or Vertex from env."""

from __future__ import annotations

import asyncio
from typing import Any

from common import SYSTEM_PROMPT, TOOLS, Bridge, log, run_tool
from google import genai
from google.genai import types


def build_config(handle: str | None) -> types.LiveConnectConfig:
    decls = [
        types.FunctionDeclaration.from_callable_with_api_option(
            callable=fn, api_option="GEMINI_API"
        )
        for fn in TOOLS.values()
    ]
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        system_instruction=types.Content(parts=[types.Part(text=SYSTEM_PROMPT)]),
        tools=[types.Tool(function_declarations=decls)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        session_resumption=types.SessionResumptionConfig(handle=handle),
    )


async def run(b: Bridge) -> None:
    client = genai.Client()  # GOOGLE_API_KEY, or Vertex env when GOOGLE_GENAI_USE_VERTEXAI=TRUE
    handle: str | None = None
    state: dict[str, Any] = {"handle": None, "resume": False}
    while True:
        state["resume"] = False
        async with client.aio.live.connect(model=b.model, config=build_config(handle)) as s:
            await b.emit(type="session.ready", model=b.model, variant="raw", resumed=bool(handle))
            log("live_connected", resumed=bool(handle))
            tasks = [
                asyncio.create_task(_pump_in(s, b, state)),
                asyncio.create_task(_pump_out(s, b, state)),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                t.result()  # re-raise errors
        if not state["resume"]:
            return
        handle = state["handle"]
        log("resuming", handle_present=bool(handle))


async def _pump_in(s: Any, b: Bridge, state: dict[str, Any]) -> None:
    while True:
        kind, payload = await b.inq.get()
        if kind == "audio":
            await s.send_realtime_input(
                audio=types.Blob(data=payload, mime_type="audio/pcm;rate=16000")
            )
        elif kind == "text":
            await s.send_realtime_input(text=payload)
        elif kind == "resume":
            state["resume"] = True
            return
        elif kind == "stop":
            return


async def _pump_out(s: Any, b: Bridge, state: dict[str, Any]) -> None:
    while True:
        got_any = False
        async for msg in s.receive():
            got_any = True
            sc = msg.server_content
            if sc:
                if sc.interrupted:
                    await b.flush()  # same tick as the interrupted signal
                    log("interrupted")
                if sc.model_turn:
                    for part in sc.model_turn.parts or []:
                        if part.inline_data and part.inline_data.data:
                            await b.emit_audio(part.inline_data.data)
                if sc.input_transcription and sc.input_transcription.text:
                    await b.emit(type="transcript.user", text=sc.input_transcription.text)
                if sc.output_transcription and sc.output_transcription.text:
                    await b.emit(type="transcript.agent", text=sc.output_transcription.text)
                if sc.turn_complete:
                    await b.emit(type="state", value="listening")
            if msg.tool_call:
                calls = msg.tool_call.function_calls or []
                names = [c.name for c in calls]
                log("tool_call_batch", n=len(calls), names=names)
                await b.emit(
                    type="tool.call",
                    n_in_batch=len(calls),
                    names=names,
                    args=[c.args for c in calls],
                )
                responses = [
                    types.FunctionResponse(id=c.id, name=c.name, response=run_tool(c.name, c.args))
                    for c in calls
                ]
                await b.emit(type="tool.result", results=[r.response for r in responses])
                await s.send_tool_response(function_responses=responses)
            if msg.usage_metadata:
                u = msg.usage_metadata
                log("usage_msg", **u.model_dump(exclude_none=True, mode="json"))
                b.add_usage(u.prompt_token_count, u.response_token_count, u.total_token_count)
                await b.emit(type="usage", **b.usage)
            if msg.session_resumption_update:
                upd = msg.session_resumption_update
                if upd.new_handle:
                    state["handle"] = upd.new_handle
                log("resumption_update", resumable=upd.resumable, has_handle=bool(upd.new_handle))
            if msg.go_away:
                log("go_away", time_left=str(msg.go_away.time_left))
                await b.emit(type="error", code="GO_AWAY", message=str(msg.go_away.time_left))
        if not got_any:
            await asyncio.sleep(0.2)
