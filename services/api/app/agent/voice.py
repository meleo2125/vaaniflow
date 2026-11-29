"""Bridge PCM, transcripts and guarded order tools for a native Live voice session."""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass, field
from math import isfinite
from time import monotonic, time_ns
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from app.agent.evidence import is_affirmative
from app.agent.live import LiveSession
from app.agent.tools import dispatch, turn_evidence
from app.connectors.firestore import Record
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.matching import phonetic, tokens

REASK = "Awaaz clear nahi aayi, dobara bolna?"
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
NON_HINGLISH = frozenset("¿¡ñőű")

# A tool can arrive before the independent ASR stream completes. Fail closed if it never does.
TRANSCRIPT_WAIT_SECONDS = 3


def normalize_voice_numbers(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        before = tokens(text[: match.start()])
        after = tokens(text[match.end() :])
        neighbors = before[-1:] + after[:1]
        if any(
            word in NUMBER_WORDS or word in NUMBER_MODIFIERS or word.isdecimal()
            for word in neighbors
        ):
            return "invalidnumber"
        return NUMBER_WORDS.get(match[0].casefold(), match[0])

    return NUMBER_PATTERN.sub(replace, text)


def is_junk(text: str, lexicon: set[str], snr_db: float | None) -> bool:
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
        return not (word.isdecimal() or word in YES_NO or word in NUMBER_WORDS)
    phonetics = {phonetic(word) for word in lexicon}
    return not any(
        word in COMMANDS or word in lexicon or phonetic(word) in phonetics for word in words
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


def _tool_failure(code: str, message: str, next_hint: str) -> dict:
    return {"ok": False, "code": code, "message": message, "data": {"next": next_hint}}


def language_hint(text: str, provider_code: str | None) -> str:
    code = (provider_code or "").split("-")[0].lower()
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
    output_parts: list[str] = field(default_factory=list)
    pending: list[types.FunctionCall] = field(default_factory=list)
    evidence: SpeechEvidence | None = None
    rejected: bool = False
    confirmed: bool = False
    readback: tuple[str, int, str] | None = None
    first_audio_at: int | None = None
    tool_ms: int = 0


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
        self.shown_readback: tuple[str, int] | None = None
        self.snr: float | None = None
        self.speech_end: int | None = None
        self.engine_lock = asyncio.Lock()
        self.interrupted = False

    async def emit(self, kind: str, **fields: object) -> None:
        await self.ws.send_json({"type": kind, **fields})

    async def _reject(self) -> None:
        self.turn.rejected = True
        self.shown_readback = None
        self.engine.record_user_turn("")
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
        if self.turn.evidence is not None or self.turn.rejected:
            return
        if transcription.text:
            self.turn.input_parts.append(transcription.text)
        text = "".join(self.turn.input_parts).strip()
        final = transcription.finished is True
        if text:
            await self.emit(
                "transcript.user",
                text=text,
                final=final,
                lang=language_hint(text, transcription.language_code),
            )
        if not final:
            return
        await self.emit("state", value="thinking")
        if is_junk(text, self.lexicon, self.snr):
            await self._reject()
        else:
            draft = self.engine.draft
            self.turn.confirmed = bool(
                draft and self.shown_readback == (draft.id, draft.version) and is_affirmative(text)
            )
            # A new input consumes the previous read-back, including when it edits the draft.
            self.shown_readback = None
            self.engine.record_user_turn(text if self.turn.confirmed else "")
            async with self.engine_lock:
                self.turn.evidence = await asyncio.to_thread(
                    turn_evidence,
                    self.engine,
                    normalize_voice_numbers(text),
                    uuid4().hex,
                    typed=False,
                    snr_db=self.snr,
                    skus=self.skus,
                )
        await self._tools()

    async def _tools(self) -> None:
        if not self.turn.rejected and self.turn.evidence is None:
            return
        calls, self.turn.pending = self.turn.pending, []
        responses = []
        for call in calls:
            start = monotonic()
            if self.turn.rejected:
                result = _tool_failure("INVALID_STATE", REASK, f"Say '{REASK}' and nothing else")
            elif call.name == "confirm_order" and not self.turn.confirmed:
                result = _tool_failure(
                    "NO_USER_CONFIRMATION",
                    "Read back the current draft and wait for confirmation.",
                    "Call readback first, speak it, and wait for a new direct yes.",
                )
            else:
                query = (call.args or {}).get("query")
                if call.name == "find_sku" and isinstance(query, str):
                    call = call.model_copy(
                        update={"args": {**call.args, "query": normalize_voice_numbers(query)}}
                    )
                async with self.engine_lock:
                    result = await asyncio.to_thread(
                        dispatch, self.engine, call, self.turn.evidence
                    )
            self.turn.tool_ms += int((monotonic() - start) * 1000)
            if result["ok"]:
                data = result["data"]
                if call.name == "readback":
                    self.turn.readback = (data["draft_id"], data["version"], data["speak"])
                elif call.name in ("confirm_order", "undo_order"):
                    await self.emit(
                        "order.update", order_id=data["order_id"], status=data["status"]
                    )
            responses.append(types.FunctionResponse(id=call.id, name=call.name, response=result))
        if responses:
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
        if turn.first_audio_at is not None and speech_end is not None:
            await self.emit(
                "latency",
                first_audio_ms=max(0, turn.first_audio_at - speech_end),
                tool_ms_total=turn.tool_ms,
            )
        await self.emit("state", value="listening")

    async def on_message(self, message: types.LiveServerMessage) -> None:
        content = message.server_content
        if content and content.interrupted:
            await self.emit("audio.flush")
            self.shown_readback = None
            self.speech_end = None
            self.turn = VoiceTurn()
            self.interrupted = True
        if message.tool_call_cancellation:
            ids = set(message.tool_call_cancellation.ids or [])
            self.turn.pending = [call for call in self.turn.pending if call.id not in ids]
        if message.tool_call:
            self.turn.pending.extend(message.tool_call.function_calls or [])
        if content:
            if content.input_transcription:
                await self._input(content.input_transcription)
            if not self.interrupted and self.turn.evidence is not None:
                transcription = content.output_transcription
                if transcription and transcription.text:
                    self.turn.output_parts.append(transcription.text)
                    await self.emit(
                        "transcript.agent",
                        text="".join(self.turn.output_parts).strip(),
                        final=False,
                    )
                parts = content.model_turn.parts if content.model_turn else None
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
                        await self._reject()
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
                        self.speech_end = timestamp
                case "undo":
                    args = {key: value for key, value in event.items() if key != "type"}
                    async with self.engine_lock:
                        result = await asyncio.to_thread(self.engine.undo_order, args)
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
