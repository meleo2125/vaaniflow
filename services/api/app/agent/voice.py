"""Bridge PCM, transcripts and guarded order tools for a native Live voice session."""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import partial
from math import isfinite
from time import monotonic, time_ns
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from app.agent.evidence import (
    PendingProduct,
    PendingQuantity,
    is_affirmative,
    pending_product,
    pending_quantity,
)
from app.agent.live import LiveSession
from app.agent.tools import READ_ONLY_TOOLS, dispatch, dispatch_batch, turn_evidence
from app.connectors.firestore import Record
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.matching import phonetic, tokens

REASK = "Awaaz clear nahi aayi, dobara bolna?"
QUANTITY_REASK = "Kitne bag ya case chahiye? Quantity aur unit dobara boliye."
PRODUCT_REASK = "Kaunsa product chahiye? Product ka naam aur pack size boliye."
PRODUCT_NAME_REASK = "Kaunsa product chahiye? Sirf product ka naam boliye."
# D-52 uses explicit pack and command vocabulary. Filler words are deliberately absent.
COMMANDS = frozenset(
    "order likh likho confirm confirmation undo cancel wapas dobara nahi nahin nhi no na "
    "haan han haa ha yes readback repeat badlo badal बताइए लिख लिखो ऑर्डर नहीं हाँ हां "
    "वापस बदल आर्डर कन्फर्म ஆம் இல்லை".split()
)
YES_NO = frozenset("haan han haa ha yes no na nahi nahin nhi हाँ हां नहीं ஆம் இல்லை".split())
# Only independent, unambiguous whole-word forms are corroborated. Ambiguous quantities re-ask.
NUMBER_WORDS = {
    word: str(number)
    for number, spellings in {
        1: "ek एक one ஒன்று",
        2: "do दो two இரண்டு",
        3: "teen तीन three மூன்று",
        4: "char chaar चार four நான்கு",
        5: "panch paanch पाँच पांच five ஐந்து",
        6: "chhe chhah chah छः छह छे six ஆறு",
        7: "saat सात seven ஏழு",
        8: "aath आठ eight எட்டு",
        9: "nau नौ nine ஒன்பது",
        10: "das dus दस ten பத்து",
        25: "pachis pachchis पच्चीस",
        50: "pachas pachaas पचास",
    }.items()
    for word in spellings.split()
}
# Keep punctuation, ranges, signs and decimals available to the strict quantity checker.
NUMBER_PATTERN = re.compile(
    r"(?<![\w-])(?:"
    + "|".join(sorted(NUMBER_WORDS, key=lambda word: (-len(word), word)))
    + r"|\d+)(?![\w-])",
    re.IGNORECASE,
)
NUMBER_MODIFIERS = frozenset(
    "minus negative point decimal half twenty thirty forty fifty sixty seventy eighty ninety "
    "hundred thousand lakh crore sau hazaar adha aadha डेढ़ ढाई आधा सौ हजार हज़ार "
    "दशमलव முப்பது நூறு ஆயிரம்".split()
)
NON_HINGLISH = frozenset("¿¡ñőűãõçè")
SUPPORTED_INPUT_LANGUAGES = frozenset({"hi", "en", "ta", "und", "mul"})

# A tool can arrive before the independent ASR stream completes. Fail closed if it never does.
TRANSCRIPT_WAIT_SECONDS = 3


def normalize_voice_numbers(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        before = tokens(text[: match.start()])
        word = match[0].casefold()
        if word in {"do", "दो"} and before[-1:] in {("kar",), ("कर",), ("likh",), ("लिख",)}:
            return match[0]
        after = tokens(text[match.end() :])
        neighbors = before[-1:] + after[:1]
        if any(
            word in NUMBER_WORDS or word in NUMBER_MODIFIERS or word.isdecimal()
            for word in neighbors
        ):
            return "invalidnumber"
        return NUMBER_WORDS.get(word, match[0])

    return NUMBER_PATTERN.sub(replace, text)


def _base_language(code: str | None) -> str:
    return (code or "").lower().split("-")[0]


def is_junk(
    text: str,
    lexicon: set[str],
    snr_db: float | None,
    *,
    language_code: str | None = None,
    verified_product_reply: bool = False,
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
    if len(words) == 1:
        word = words[0]
        return not (
            verified_product_reply or word.isdecimal() or word in YES_NO or word in NUMBER_WORDS
        )
    phonetics = {phonetic(word) for word in lexicon}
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
    return {word for label in labels for word in tokens(label) if any(c.isalpha() for c in word)}


def _has_unverified_quantity(call: types.FunctionCall, evidence: SpeechEvidence) -> bool:
    args = call.args or {}
    if call.name == "upsert_draft":
        lines = args.get("lines")
        lines = lines if isinstance(lines, list) else []
    elif call.name == "edit_draft_line":
        lines = [args]
    else:
        return False
    return any(
        isinstance(line, dict)
        and isinstance(sku := line.get("sku_id"), str)
        and type(qty := line.get("qty")) is int
        and evidence.quantity_for(sku) != qty
        for line in lines
    )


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


def _readback_words(text: str) -> tuple[str, ...]:
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return tokens(normalize_voice_numbers(text))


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
    clarification: str | None = None
    product_reply: str | None = None
    readback: tuple[str, int, str] | None = None
    first_audio_at: int | None = None
    tool_ms: int = 0
    first_token_traced: bool = False


class VoiceSession:
    def __init__(
        self,
        ws: WebSocket,
        engine: OrderEngine,
        live: LiveSession,
        lexicon: set[str],
        *,
        skus: list[Record] | None = None,
    ) -> None:
        self.ws = ws
        self.engine = engine
        self.live = live
        self.lexicon = lexicon
        self.skus = skus
        self.turn = VoiceTurn()
        self.awaiting_quantity: PendingQuantity | None = None
        self.awaiting_product: PendingProduct | None = None
        self.shown_readback: tuple[str, int] | None = None
        self.snr: float | None = None
        self.speech_end: int | None = None
        self.speech_end_rx: float | None = None
        self.engine_lock = asyncio.Lock()
        self.turn_lock = asyncio.Lock()
        self.interrupted = False

    async def emit(self, kind: str, **fields: object) -> None:
        await self.ws.send_json({"type": kind, **fields})

    async def _reject(self, *, notify: bool = True) -> None:
        self.turn.rejected = True
        self.shown_readback = None
        self.engine.record_user_turn("")
        if notify:
            await self.emit("transcript.agent", text=REASK, final=True)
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
                {"chars": len(text), "speech_end_seen": self.speech_end_rx is not None},
            )
        await self.emit("state", value="thinking")
        async with self.engine_lock:
            self.turn.evidence = await asyncio.to_thread(self._order_evidence, text)
        if self.turn.evidence is None:
            await self._reject()
        else:
            draft = self.engine.draft
            self.turn.confirmed = bool(
                draft and self.shown_readback == (draft.id, draft.version) and is_affirmative(text)
            )
            self.shown_readback = None
            self.engine.record_user_turn(text if self.turn.confirmed else "")
            if waiting := self.awaiting_product:
                await self._clarify(PRODUCT_NAME_REASK if waiting.size else PRODUCT_REASK)
        await self._tools()

    def _order_evidence(self, raw_text: str) -> SpeechEvidence | None:
        catalog = self.engine.erp.list_skus() if self.skus is None else self.skus
        text = normalize_voice_numbers(raw_text)
        waiting = self.awaiting_product
        reply = waiting.resolve(text, self.engine.pack, catalog) if waiting else None
        if is_junk(
            raw_text,
            self.lexicon,
            self.snr,
            language_code=self.turn.input_language,
            verified_product_reply=reply is not None,
        ):
            return None
        awaiting = self.awaiting_quantity
        evidence = turn_evidence(
            self.engine,
            text,
            uuid4().hex,
            typed=False,
            snr_db=self.snr,
            skus=catalog,
            awaiting_quantity=awaiting,
        )
        if evidence.quantities:
            self.awaiting_product = None
            if awaiting and awaiting.sku_id not in evidence.quantities:
                self.awaiting_quantity = None
            return evidence

        if waiting and reply:
            self.awaiting_product = None
            self.awaiting_quantity = None
            self.turn.product_reply = reply.sku_id
            return replace(
                evidence,
                transcript=f"{waiting.transcript} {reply.transcript}",
                quantities={reply.sku_id: waiting.qty},
            )

        if product := pending_quantity(text, self.engine.pack, catalog):
            self.awaiting_quantity = product
            return evidence

        fresh = pending_product(text, self.engine.pack, catalog)
        if waiting and (is_affirmative(text) or waiting.is_quantity_reply(text, self.engine.pack)):
            if fresh and (fresh.qty, fresh.unit) != (waiting.qty, waiting.unit):
                # A conflicting count starts a new request rather than inheriting an old one.
                self.awaiting_product = fresh
            return evidence
        self.awaiting_product = fresh
        if not (awaiting and awaiting.is_quantity_reply(text, self.engine.pack)):
            self.awaiting_quantity = None
        return evidence

    async def _clarify(self, question: str) -> None:
        self.turn.clarification = question
        await self.emit("transcript.agent", text=question, final=True)

    async def _gate(self, call: types.FunctionCall) -> tuple[types.FunctionCall, dict | None]:
        """Return a failure result when a guard blocks the call, else the call to dispatch."""
        if self.turn.rejected:
            return call, _tool_failure("INVALID_STATE", REASK, f"Say '{REASK}' and nothing else")
        if self.turn.clarification and call.name != "find_customer":
            return call, _tool_failure(
                "INVALID_STATE",
                self.turn.clarification,
                f"Say '{self.turn.clarification}' and wait for a new reply.",
            )
        if self.turn.evidence and _has_unverified_quantity(call, self.turn.evidence):
            await self._clarify(QUANTITY_REASK)
            return call, _tool_failure(
                "INVALID_STATE",
                "The rep's transcript does not corroborate the quantity and selling unit.",
                f"Say '{QUANTITY_REASK}' and wait for a new reply.",
            )
        if (
            call.name == "edit_draft_line"
            and self.engine.draft is None
            and self.awaiting_quantity
            and self.turn.evidence is not None
            and self.turn.evidence.quantity_for(self.awaiting_quantity.sku_id) is not None
        ):
            return call, _tool_failure(
                "INVALID_STATE",
                "The rep just supplied the quantity for the first line.",
                "Use upsert_draft with the previously identified retailer and product "
                "and the quantity from the rep's latest reply.",
            )
        if call.name == "confirm_order" and not self.turn.confirmed:
            return call, _tool_failure(
                "NO_USER_CONFIRMATION",
                "Read back the current draft and wait for confirmation.",
                "Call readback first, speak it, and wait for a new direct yes.",
            )
        query = (call.args or {}).get("query")
        if call.name == "find_sku" and isinstance(query, str):
            call = call.model_copy(
                update={
                    "args": {
                        **call.args,
                        "query": self.turn.product_reply or normalize_voice_numbers(query),
                    }
                }
            )
        return call, None

    async def _after(self, call: types.FunctionCall, result: dict) -> None:
        if not result["ok"]:
            return
        if call.name in ("upsert_draft", "edit_draft_line"):
            self.awaiting_quantity = None
        data = result["data"]
        if call.name == "readback":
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
                    self.engine, lookups, self.turn.evidence, dispatcher=dispatch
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
                    result = await asyncio.to_thread(
                        dispatch, self.engine, call, self.turn.evidence
                    )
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
        draft = self.engine.draft
        if (
            draft
            and turn.readback
            and turn.readback[:2] == (draft.id, draft.version)
            and turn.first_audio_at is not None
        ):
            expected = _readback_words(turn.readback[2])
            if _readback_words(transcript)[: len(expected)] == expected:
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
            if (
                not self.interrupted
                and self.turn.evidence is not None
                and self.turn.clarification is None
            ):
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
                        and self.turn.clarification is None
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

    async def run(self) -> None:
        tasks = {
            asyncio.create_task(self._receive_client()),
            asyncio.create_task(self._receive_live()),
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
