"""Variant (a): ADK Runner.run_live with a LiveRequestQueue (BIDI streaming)."""

from __future__ import annotations

import asyncio
import uuid

from common import SYSTEM_PROMPT, TOOLS, Bridge, log
from google.adk.agents import LlmAgent
from google.adk.agents.live_request_queue import LiveRequestQueue
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types


async def run(b: Bridge) -> None:
    agent = LlmAgent(
        name="sp1_agent",
        model=b.model,
        instruction=SYSTEM_PROMPT,
        tools=list(TOOLS.values()),
    )
    sessions = InMemorySessionService()
    runner = Runner(app_name="sp1", agent=agent, session_service=sessions)
    user_id, session_id = "R-01", str(uuid.uuid4())
    await sessions.create_session(app_name="sp1", user_id=user_id, session_id=session_id)
    queue = LiveRequestQueue()
    run_config = RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        session_resumption=types.SessionResumptionConfig(),
    )
    await b.emit(type="session.ready", model=b.model, variant="adk", session_id=session_id)

    async def pump_in() -> None:
        while True:
            kind, payload = await b.inq.get()
            if kind == "audio":
                queue.send_realtime(types.Blob(data=payload, mime_type="audio/pcm;rate=16000"))
            elif kind == "text":
                queue.send_content(types.Content(role="user", parts=[types.Part(text=payload)]))
            elif kind == "stop":
                queue.close()
                return
            elif kind == "resume":
                await b.emit(
                    type="error", code="NOT_IMPLEMENTED", message="resume test is raw variant only"
                )

    pump = asyncio.create_task(pump_in())
    try:
        async for ev in runner.run_live(
            user_id=user_id, session_id=session_id, live_request_queue=queue, run_config=run_config
        ):
            if ev.interrupted:
                await b.flush()
                log("interrupted")
            calls = []
            if ev.content and ev.content.parts:
                for part in ev.content.parts:
                    if part.inline_data and part.inline_data.data:
                        await b.emit_audio(part.inline_data.data)
                    if part.function_call:
                        calls.append(part.function_call)
                    if part.function_response:
                        await b.emit(type="tool.result", results=[part.function_response.response])
            if calls:
                names = [c.name for c in calls]
                log("tool_call_batch", n=len(calls), names=names)
                await b.emit(
                    type="tool.call",
                    n_in_batch=len(calls),
                    names=names,
                    args=[c.args for c in calls],
                )
            if ev.input_transcription and ev.input_transcription.text:
                await b.emit(type="transcript.user", text=ev.input_transcription.text)
            if ev.output_transcription and ev.output_transcription.text:
                await b.emit(type="transcript.agent", text=ev.output_transcription.text)
            if ev.turn_complete:
                await b.emit(type="state", value="listening")
            if ev.usage_metadata:
                u = ev.usage_metadata
                b.add_usage(
                    u.prompt_token_count,
                    getattr(u, "response_token_count", None)
                    or getattr(u, "candidates_token_count", None),
                    u.total_token_count,
                )
                await b.emit(type="usage", **b.usage)
            if ev.live_session_resumption_update:
                upd = ev.live_session_resumption_update
                log("resumption_update", resumable=upd.resumable, has_handle=bool(upd.new_handle))
            if ev.go_away:
                log("go_away", time_left=str(ev.go_away.time_left))
                await b.emit(type="error", code="GO_AWAY", message=str(ev.go_away.time_left))
            if ev.error_code or ev.error_message:
                log("adk_error", code=ev.error_code, message=ev.error_message)
                await b.emit(type="error", code=str(ev.error_code), message=str(ev.error_message))
    finally:
        pump.cancel()
        queue.close()
