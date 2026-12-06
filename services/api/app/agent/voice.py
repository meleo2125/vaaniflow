"""Bridge PCM, transcripts and guarded order tools for a native Live voice session."""

import asyncio
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from math import isfinite
from time import monotonic, time_ns
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from app.agent.approval_bridge import ApprovalBridge
from app.agent.events import approval_event, draft_event
from app.agent.evidence import is_affirmative
from app.agent.live import LiveSession
from app.agent.tools import READ_ONLY_TOOLS, dispatch, dispatch_batch
from app.connectors.firestore import Record
from app.engine import approvals
from app.engine.claims import error_message, model_correction
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.matching import phonetic, tokens
from app.engine.trace import conversation_detail
from app.mcp.host import McpToolHost
from app.mcp.server import ALLOW
from app.packs import ActionPack

REASK = "Awaaz clear nahi aayi, dobara bolna?"
# D-52 uses explicit pack and command vocabulary. Filler words are deliberately absent.
COMMANDS = frozenset(
    "order likh likho confirm confirmation undo cancel wapas dobara nahi nahin nhi no na "
    "haan han haa ha yes readback repeat badlo badal बताइए लिख लिखो ऑर्डर नहीं हाँ हां "
    "वापस बदल आर्डर कन्फर्म ஆம் இல்லை कैंसिल कैंसल अच्छा ठीक theek thik accha achha".split()
)
YES_NO = frozenset("haan han haa ha yes no na nahi nahin nhi हाँ हां यस नहीं ஆம் இல்லை".split())
NON_HINGLISH = frozenset("¿¡ñőűãõçè")
SUPPORTED_INPUT_LANGUAGES = frozenset({"hi", "en", "ta", "und", "mul"})

# A tool can arrive before the independent ASR stream completes. Fail closed if it never does.
TRANSCRIPT_WAIT_SECONDS = 3


def _base_language(code: str | None) -> str:
    return (code or "").lower().split("-")[0]


def is_junk(
    text: str,
    lexicon: set[str],
    snr_db: float | None,
    *,
    language_code: str | None = None,
    open_words: int | None = None,
    question_words: frozenset[str] = frozenset(),
) -> bool:
    language = _base_language(language_code)
    if language and language not in SUPPORTED_INPUT_LANGUAGES:
        return True
    if snr_db is not None and snr_db < 5:  # D-52
        return True
    for char in unicodedata.normalize("NFKC", text).casefold():
        if char in NON_HINGLISH or (
            char.isalpha()
            and not unicodedata.name(char, "").startswith(("LATIN ", "DEVANAGARI ", "TAMIL "))
        ):
            return True
    words = tokens(text)
    phonetics = {phonetic(word) for word in lexicon}
    if len(words) == 1:
        word = words[0]
        return not (
            word.isdecimal() or word in YES_NO or word in lexicon or phonetic(word) in phonetics
        )
    if (
        open_words is not None
        and sum(any(c.isalpha() for c in w) for w in words) >= open_words
        and any(word in question_words for word in words)
    ):
        return False  # D-77: a real question is not noise
    return not any(
        word in COMMANDS or word.removesuffix("s") in lexicon or phonetic(word) in phonetics
        for word in words
    )


def voice_lexicon(engine: OrderEngine, customers: list[Record], skus: list[Record]) -> set[str]:
    labels = [
        alias
        for entries in engine.pack.lexicon.values()
        for key, aliases in entries.items()
        if isinstance(aliases, list) and key != "normalise"
        for alias in aliases
    ]
    for record in customers + skus:
        labels.extend([str(record["name"]), *record.get("aliases", [])])
    words = {word for label in labels for word in tokens(label) if any(c.isalpha() for c in word)}
    return words | {word for word in engine.pack.lexicon["number_words"] if word.isalpha()}


def _tool_failure(code: str, message: str, next_hint: str) -> dict:
    return {"ok": False, "code": code, "message": message, "data": {"next": next_hint}}


def language_hint(text: str, provider_code: str | None) -> str:
    code = _base_language(provider_code)
    if code and code not in SUPPORTED_INPUT_LANGUAGES:
        return code
    if code == "ta" or any("\u0b80" <= char <= "\u0bff" for char in text):
        return "ta-en"
    if code == "hi" or any("\u0900" <= char <= "\u097f" for char in text):
        return "hi-en"
    return "en" if code == "en" else "hi-en"


def _readback_words(text: str, pack: ActionPack) -> tuple[str, ...]:
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    numbers = pack.lexicon["number_words"]
    return tuple(str(numbers.get(word, word)) for word in tokens(text))


@dataclass
class VoiceTurn:
    input_parts: list[str] = field(default_factory=list)
    input_finished: bool | None = None
    input_language: str | None = None
    generation_done: bool = False
    reply_started: bool = False
    answered_tool: bool = False
    waiting_for_follow_up: bool = False
    output_parts: list[str] = field(default_factory=list)
    pending: list[types.FunctionCall] = field(default_factory=list)
    evidence: SpeechEvidence | None = None
    rejected: bool = False
    confirmed: bool = False
    # The draft (id, version) whose read-back the rep's yes answered.
    confirmed_for: tuple[str, int] | None = None
    readback: tuple[str, int, str] | None = None
    first_audio_at: int | None = None
    tool_ms: int = 0
    first_token_traced: bool = False
    correction: bool = False


class VoiceSession:
    def __init__(
        self,
        ws: WebSocket,
        engine: OrderEngine,
        live: LiveSession,
        lexicon: set[str],
        bridge: ApprovalBridge | None = None,
        *,
        mcp: bool = False,
    ) -> None:
        self.ws = ws
        self.engine = engine
        self.live = live
        self.lexicon = lexicon
        self.bridge = bridge
        self.turn = VoiceTurn()
        self.shown_readback: tuple[str, int] | None = None
        self.snr: float | None = None
        self.speech_end: int | None = None
        self.speech_end_rx: float | None = None
        self.engine_lock = asyncio.Lock()
        self.turn_lock = asyncio.Lock()
        self.interrupted = False
        self.background: set[asyncio.Task[None]] = set()
        self.host = (
            McpToolHost(
                engine,
                gate=self._mcp_gate,
                evidence=lambda: self.turn.evidence or SpeechEvidence(),
            )
            if mcp
            else None
        )

    def _yes_stands(self) -> bool:
        """The rep's yes this turn answered the read-back of the draft that is still current."""
        draft = self.engine.draft
        return bool(
            self.turn.confirmed and draft and self.turn.confirmed_for == (draft.id, draft.version)
        )

    def _mcp_gate(self, name: str, args: dict[str, object]) -> object:
        """Confirm only on this turn's own direct yes after a spoken read-back."""
        if name == "confirm_order" and not self._yes_stands():
            return _tool_failure(
                "NO_USER_CONFIRMATION",
                "Read back the current draft and wait for confirmation.",
                "Speak data.speak, ask 'Confirm karun?' and wait for a new direct yes.",
            )
        return ALLOW

    async def _call(self, call: types.FunctionCall) -> dict:
        """Run one tool call here, or through the MCP server in `mcp` mode."""
        if self.host is not None:
            return await self.host.call(call)
        return await asyncio.to_thread(dispatch, self.engine, call, self.turn.evidence)

    async def emit(self, kind: str, **fields: object) -> None:
        await self.ws.send_json({"type": kind, **fields})

    async def _reject(self, *, notify: bool = True) -> None:
        self.turn.rejected = True
        self.shown_readback = None
        self.engine.record_user_turn("", junk=True)
        if notify:
            await self.emit("transcript.agent", text=REASK, final=True)
            self._trace(
                "speak", "agent", "agent_text", 0, conversation_detail(REASK, speaker="agent")
            )
        await asyncio.to_thread(
            self.engine.emit_trace,
            self.engine.session_id,
            "heard",
            "rule",
            "junk_transcript",
            "warn",
            0,
            {},
        )

    async def _input(self, transcription: types.Transcription) -> None:
        if (
            self.turn.waiting_for_follow_up
            and self.turn.evidence is not None
            and transcription.text
        ):
            self.turn = VoiceTurn()
            self.speech_end = self.speech_end_rx = None
        if self.turn.evidence is not None or self.turn.rejected:
            return
        if transcription.text:
            self.turn.input_parts.append(transcription.text)
        self.turn.input_finished = transcription.finished
        self.turn.input_language = transcription.language_code or self.turn.input_language
        if transcription.finished is True:
            await self._finalize_input()
        elif not await self._finalize_unmarked_input():
            await self._emit_input(final=False)

    async def _emit_input(self, *, final: bool) -> str:
        text = "".join(self.turn.input_parts).strip()
        if text:
            await self.emit(
                "transcript.user",
                text=text,
                final=final,
                lang=language_hint(text, self.turn.input_language),
            )
        return text

    async def _finalize_unmarked_input(self, *, complete: bool = False) -> bool:
        # Native Live can leave finished unset. Pair its non-interim transcript with
        # the microphone's end-of-speech signal before treating it as a rep turn.
        if (
            self.turn.evidence is not None
            or self.turn.rejected
            or not self.turn.input_parts
            or self.turn.input_finished is not None
            or self.speech_end is None
            or not (complete or self.turn.pending or self.turn.reply_started)
        ):
            return False
        await self._finalize_input()
        return True

    async def _on_speech_end(self, client_ts: int) -> None:
        async with self.turn_lock:
            self.speech_end = client_ts
            self.speech_end_rx = monotonic()
            await self._finalize_unmarked_input()

    def _ms_since_speech_end(self) -> int:
        if self.speech_end_rx is None:
            return 0
        return max(0, int((monotonic() - self.speech_end_rx) * 1000))

    def _trace(
        self, kind: str, actor: str, name: str, latency_ms: int, detail: dict[str, object]
    ) -> None:
        # Queued by the trace writer; the engine wrapper drops a failed write.
        self.engine.emit_trace(self.engine.session_id, kind, actor, name, "ok", latency_ms, detail)

    async def _on_audible_start(self, event: dict) -> None:
        # Both timestamps come from the browser clock, so no clock skew is involved.
        started, voiced = event.get("client_ts"), event.get("last_voiced_ts")
        if (
            type(started) is not int
            or type(voiced) is not int
            or not 0 <= started - voiced <= 60_000
        ):
            return
        detail: dict[str, object] = {}
        output = event.get("output_latency_ms")
        if type(output) in (int, float) and 0 <= output <= 5_000:
            detail["output_latency_ms"] = output
        self._trace("speak", "system", "audible_start", started - voiced, detail)

    async def _finalize_input(self) -> None:
        text = await self._emit_input(final=True)
        if text:
            self._trace(
                "heard",
                "system",
                "transcript_final",
                self._ms_since_speech_end(),
                conversation_detail(
                    text, speaker="rep", speech_end_seen=self.speech_end_rx is not None
                ),
            )
        await self.emit("state", value="thinking")
        async with self.engine_lock:
            self.turn.evidence = await asyncio.to_thread(self._order_evidence, text)
            if self.turn.evidence is not None:
                self.engine.hear(self.turn.evidence)
        if self.turn.evidence is None:
            await self._reject()
        else:
            draft = self.engine.draft
            self.turn.confirmed = bool(
                draft and self.shown_readback == (draft.id, draft.version) and is_affirmative(text)
            )
            self.turn.confirmed_for = (
                (draft.id, draft.version) if draft and self.turn.confirmed else None
            )
            self.shown_readback = None
            self.engine.record_user_turn(text if self.turn.confirmed else "", heard=text)
        await self._tools()

    def _order_evidence(self, raw_text: str) -> SpeechEvidence | None:
        if is_junk(
            raw_text,
            self.lexicon,
            self.snr,
            language_code=self.turn.input_language,
            open_words=self.engine.pack.open_question_min_words,
            question_words=frozenset(self.engine.pack.open_question_words),
        ):
            return None
        return SpeechEvidence(
            transcript=raw_text, turn_id=uuid4().hex, typed=False, snr_db=self.snr
        )

    async def _gate(self, call: types.FunctionCall) -> tuple[types.FunctionCall, dict | None]:
        """Return a failure result when a guard blocks the call, else the call to dispatch."""
        if self.turn.rejected:
            return call, _tool_failure("INVALID_STATE", REASK, f"Say '{REASK}' and nothing else")
        if call.name == "confirm_order" and not self._yes_stands():
            # Without a fresh read-back the rep's next yes could never count: the model would
            # repeat the old text and loop. Take the current read-back now so the engine can
            # check it when it is spoken.
            speak = await self._refresh_readback()
            return call, _tool_failure(
                "NO_USER_CONFIRMATION",
                "Read back the current draft and wait for confirmation.",
                (
                    f"Speak this word for word, then ask 'Confirm karun?' and wait for a new "
                    f"direct yes: {speak}"
                    if speak
                    else "Call readback first, speak it, and wait for a new direct yes."
                ),
            )
        return call, None

    async def _refresh_readback(self) -> str | None:
        """The current draft's read-back, armed to be checked against what the agent speaks."""
        if self.engine.draft is None:
            return None
        async with self.engine_lock:
            result = await self._call(types.FunctionCall(name="readback", args={}))
        if not result["ok"]:
            return None
        data = result["data"]
        self.turn.readback = (data["draft_id"], data["version"], data["speak"])
        return str(data["speak"])

    async def _after(self, call: types.FunctionCall, result: dict) -> None:
        if not result["ok"]:
            return
        data = result["data"]
        if call.name == "request_approval" and self.bridge is not None:
            self.bridge.watch(data["approval_id"])
            await self.ws.send_json(approval_event(data["approval_id"], data["status"]))
        elif call.name in ("update_order", "draft_order"):
            await self.ws.send_json(draft_event(data))
            if data.get("speak"):
                self.turn.readback = (data["draft_id"], data["version"], str(data["speak"]))
        elif call.name == "readback":
            self.turn.readback = (data["draft_id"], data["version"], data["speak"])
        elif call.name in ("confirm_order", "undo_order"):
            await self.emit("order.update", order_id=data["order_id"], status=data["status"])

    async def _tools(self) -> None:
        if not self.turn.rejected and self.turn.evidence is None:
            return
        calls, self.turn.pending = self.turn.pending, []
        started = monotonic()
        responses: list[types.FunctionResponse] = []
        lookups: list[types.FunctionCall] = []

        async def answer(call: types.FunctionCall, result: dict) -> None:
            await self._after(call, result)
            responses.append(types.FunctionResponse(id=call.id, name=call.name, response=result))

        async def run_lookups() -> None:
            # Catalog lookups change no state, so one batch of them can run at once.
            if not lookups:
                return
            async with self.engine_lock:
                batch = await dispatch_batch(
                    self.engine,
                    lookups,
                    self.turn.evidence,
                    dispatcher=dispatch,
                    caller=self.host.call if self.host else None,
                )
            for call, result in zip(lookups, batch, strict=True):
                await answer(call, result)
            lookups.clear()

        for call in calls:
            call, blocked = await self._gate(call)
            if blocked is not None:
                await run_lookups()
                await answer(call, blocked)
            elif call.name in READ_ONLY_TOOLS:
                lookups.append(call)
            else:
                await run_lookups()
                async with self.engine_lock:
                    result = await self._call(call)
                await answer(call, result)
        await run_lookups()
        self.turn.tool_ms += int((monotonic() - started) * 1000)
        if responses:
            self.turn.answered_tool = True
            await self.live.send_tool_response(function_responses=responses)

    async def _finish(self) -> None:
        turn, self.turn = self.turn, VoiceTurn()
        transcript = "".join(turn.output_parts).strip()
        if transcript:
            await self.emit("transcript.agent", text=transcript, final=True)
            self._trace(
                "speak", "agent", "agent_text", 0, conversation_detail(transcript, speaker="agent")
            )
            await self._check_claim(turn, transcript)
        draft = self.engine.draft
        if (
            draft
            and turn.readback
            and turn.readback[:2] == (draft.id, draft.version)
            and turn.first_audio_at is not None
        ):
            pack = self.engine.pack
            expected = _readback_words(turn.readback[2], pack)
            spoken = _readback_words(transcript, pack)
            if any(
                spoken[start : start + len(expected)] == expected
                for start in range(len(spoken) - len(expected) + 1)
            ):
                self.shown_readback = turn.readback[:2]
            else:
                await self.emit(
                    "error",
                    code="READBACK_REQUIRED",
                    message="The spoken read-back was incomplete. Ask to hear the order again.",
                )
        speech_end, self.speech_end = self.speech_end, None
        self.speech_end_rx = None
        if (
            turn.first_audio_at is not None
            and speech_end is not None
            and turn.first_audio_at >= speech_end
        ):
            await self.emit(
                "latency",
                first_audio_ms=turn.first_audio_at - speech_end,
                tool_ms_total=turn.tool_ms,
            )
        await self.emit("state", value="listening")

    async def _check_claim(self, turn: VoiceTurn, transcript: str) -> None:
        """D-51: the audio already played, so flag a false claim and make the model correct it.

        A correction turn that claims again is flagged but not corrected a second time.
        """
        evidence = turn.evidence
        claim = self.engine.check_claim(transcript, evidence.turn_id if evidence else None)
        if claim is None:
            return
        await self.emit("error", code="FALSE_COMPLETION_CLAIM", message=error_message(claim))
        if not turn.correction:
            # The correction waits for a quiet moment, so the engine may have moved on by then:
            # its text is written when it is sent, and dropped if the claim has since come true.
            task = asyncio.create_task(
                self._inject(
                    lambda: model_correction(claim, self.engine.claims.status),
                    correction=True,
                    skip=lambda: self.engine.claims.status == claim.kind,
                )
            )
            self.background.add(task)
            task.add_done_callback(self.background.discard)

    async def on_message(self, message: types.LiveServerMessage) -> None:
        async with self.turn_lock:
            await self._process_message(message)

    async def _process_message(self, message: types.LiveServerMessage) -> None:
        content = message.server_content
        if content and content.interrupted:
            await self.emit("audio.flush")
            self.shown_readback = None
            self.speech_end = self.speech_end_rx = None
            self.turn = VoiceTurn()
            self.interrupted = True
        if message.tool_call_cancellation:
            ids = set(message.tool_call_cancellation.ids or [])
            self.turn.pending = [call for call in self.turn.pending if call.id not in ids]
        if message.tool_call:
            self.turn.pending.extend(message.tool_call.function_calls or [])
        parts = content.model_turn.parts if content and content.model_turn else None
        if (
            content
            and not self.interrupted
            and (content.output_transcription or any(part.inline_data for part in parts or []))
        ):
            self.turn.reply_started = True
        if not self.interrupted and not self.turn.first_token_traced:
            first = (
                "tool_call"
                if message.tool_call
                else "audio"
                if any(part.inline_data for part in parts or [])
                else "transcript"
                if content and content.output_transcription and content.output_transcription.text
                else None
            )
            if first:
                self.turn.first_token_traced = True
                self._trace(
                    "speak",
                    "agent",
                    "model_first_token",
                    self._ms_since_speech_end(),
                    {"first": first, "speech_end_seen": self.speech_end_rx is not None},
                )
        if content and content.input_transcription:
            await self._input(content.input_transcription)
        elif message.tool_call or self.turn.reply_started:
            await self._finalize_unmarked_input()
        if content:
            if content.generation_complete:
                self.turn.generation_done = True
            if not self.interrupted and self.turn.evidence is not None:
                transcription = content.output_transcription
                if transcription and transcription.text:
                    self.turn.output_parts.append(transcription.text)
                    await self.emit(
                        "transcript.agent",
                        text="".join(self.turn.output_parts).strip(),
                        final=False,
                    )
                for part in parts or []:
                    blob = part.inline_data
                    if blob and blob.data and (blob.mime_type or "").startswith("audio/pcm"):
                        if self.turn.first_audio_at is None:
                            await self.emit("state", value="speaking")
                            self.turn.first_audio_at = time_ns() // 1_000_000
                        await self.ws.send_bytes(blob.data)
            if (
                content.turn_complete
                and content.interaction_status != types.InteractionStatus.IN_PROGRESS
            ):
                if self.interrupted:
                    self.interrupted = False
                    await self.emit("state", value="listening")
                elif not self.turn.pending:
                    if (
                        (self.turn.input_parts or self.turn.evidence is not None)
                        and not self.turn.rejected
                        and (self.turn.answered_tool or not self.turn.generation_done)
                        and not self.turn.output_parts
                        and self.turn.first_audio_at is None
                        and content.interaction_status is None
                        and content.turn_complete_reason
                        in (
                            None,
                            types.TurnCompleteReason.TURN_COMPLETE_REASON_UNSPECIFIED,
                        )
                    ):
                        # Legacy Live can send an empty completion between tool batches.
                        self.turn.waiting_for_follow_up = True
                    else:
                        await self._finalize_unmarked_input(complete=True)
                        await self._finish()
        await self._tools()

    async def _receive_live(self) -> None:
        deadline = None
        while True:
            stream = self.live.receive()
            pending = None
            received = False
            try:
                while True:
                    pending = asyncio.ensure_future(anext(stream, None))
                    timeout = max(0, deadline - monotonic()) if deadline is not None else None
                    done, _ = await asyncio.wait({pending}, timeout=timeout)
                    if not done:
                        async with self.turn_lock:
                            if self.turn.pending:
                                await self._reject(notify=self.speech_end is not None)
                                await self._tools()
                        deadline = None
                    message = await pending
                    if message is None:
                        break
                    received = True
                    await self.on_message(message)
                    if self.turn.pending:
                        deadline = deadline or monotonic() + TRANSCRIPT_WAIT_SECONDS
                    else:
                        deadline = None
            finally:
                if pending is not None and not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
            if not received:
                return

    async def _receive_client(self) -> None:
        while True:
            frame = await self.ws.receive()
            if frame["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(frame["code"])
            if (audio := frame.get("bytes")) is not None:
                if 640 <= len(audio) <= 1280 and len(audio) % 2 == 0:
                    await self.live.send_realtime_input(
                        audio=types.Blob(data=audio, mime_type="audio/pcm;rate=16000")
                    )
                continue
            try:
                event = json.loads(frame.get("text") or "")
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            match event.get("type"):
                case "stop":
                    return
                case "noise":
                    snr = event.get("snr_db")
                    if type(snr) in (int, float) and -120 <= snr <= 120 and isfinite(snr):
                        self.snr = float(snr)
                case "speech_end":
                    timestamp = event.get("client_ts")
                    if type(timestamp) is int:
                        await self._on_speech_end(timestamp)
                case "audio.started":
                    await self._on_audible_start(event)
                case "undo":
                    args = {key: value for key, value in event.items() if key != "type"}
                    async with self.engine_lock:
                        result = await asyncio.to_thread(
                            partial(self.engine.undo_order, args, own_session_only=True)
                        )
                    if result.ok:
                        await self.emit(
                            "order.update",
                            order_id=result.data.order_id,
                            status=result.data.status,
                        )
                    else:
                        await self.emit("error", code=result.code, message=result.message)

    async def _inject(
        self,
        text: str | Callable[[], str],
        readback: tuple[str, int, str] | None = None,
        *,
        correction: bool = False,
        skip: Callable[[], bool] | None = None,
    ) -> None:
        """Speak backend news in its own turn, once the rep and the model are quiet."""
        for _ in range(100):
            async with self.turn_lock:
                turn = self.turn
                if not (turn.input_parts or turn.evidence or turn.pending or turn.reply_started):
                    if skip is not None and skip():
                        return
                    body = text() if callable(text) else text
                    evidence = SpeechEvidence(
                        transcript="", turn_id=uuid4().hex, typed=False, snr_db=self.snr
                    )
                    self.turn = VoiceTurn(
                        evidence=evidence, readback=readback, correction=correction
                    )
                    self.shown_readback = None
                    await self.emit("state", value="thinking")
                    await self.live.send_client_content(
                        turns=types.Content(role="user", parts=[types.Part(text=body)]),
                        turn_complete=True,
                    )
                    return
            await asyncio.sleep(0.1)

    async def _approval_event(self, event: dict[str, object]) -> None:
        """The owner answered. The engine has already booked or released the order; say so.

        Events are delivered per approval, so this session asked for it. The rep may have started
        another order since, so the words name the order by its ID and retailer."""
        status = str(event["status"])
        approval_id = str(event["approval_id"])
        order_id = str(event.get("order_id", ""))
        order_status = str(event.get("order_status", ""))
        name = str(event.get("customer", ""))
        total = int(event.get("total") or 0)
        await self.ws.send_json(approval_event(approval_id, status))
        if order_id and order_status in ("confirmed", "rejected"):
            update: dict[str, object] = {
                "type": "order.update",
                "order_id": order_id,
                "status": order_status,
            }
            draft = self.engine.draft
            if draft is not None and draft.approval_id != approval_id:
                update["earlier"] = True
            await self.ws.send_json(update)
        if status == "approved" and order_status == "confirmed":
            # The booking is a fact in the records, so the claim guard must not call it false.
            self.engine.claims.status = "placed"
            line = f"Approval aa gaya. Order {order_id} confirmed, {name}, total Rs {total:,}."
        elif status == "approved":
            line = (
                f"Approval aa gaya, par order {order_id} ({name}) abhi book nahi hua. "
                "Owner ERP me dekh sakte hain."
            )
        elif status == "released":
            line = (
                f"Order {order_id} ({name}) approve hua tha par book nahi ho paya, "
                "isliye release kar diya."
            )
        elif status == "expired":
            minutes = int(approvals.TIMEOUT.total_seconds() // 60)
            line = (
                f"Owner ne {minutes} minute me jawab nahi diya. Order {order_id} ({name}) nahi hua."
            )
        else:
            line = f"Owner ne order {order_id} ({name}) reject kar diya. Order nahi hua."
        await self._inject(
            f"SYSTEM EVENT: approval {approval_id} is {status}. "
            f'Say exactly: "{line}" Do not ask the rep to confirm; this is already recorded.'
        )

    async def _pump_approvals(self) -> None:
        assert self.bridge is not None
        while True:
            await self._approval_event(await self.bridge.events.get())

    async def run(self) -> None:
        if self.host:
            await self.host.start()
        tasks = {
            asyncio.create_task(self._receive_client()),
            asyncio.create_task(self._receive_live()),
        }
        if self.bridge is not None:
            tasks.add(asyncio.create_task(self._pump_approvals()))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await self.close()
            finally:
                if self.host:
                    await self.host.stop()

    async def close(self) -> None:
        """Drop corrections still waiting for a quiet moment."""
        pending = list(self.background)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.background.clear()
