"""WebSocket gateway for the local order demo."""

import asyncio
import json
import logging
import os
from datetime import datetime
from functools import partial
from hmac import compare_digest
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from firebase_admin.firestore import Client
from google.cloud.firestore_v1.base_query import FieldFilter
from google.genai import types

from app.agent.approval_bridge import ApprovalBridge, owner_sender
from app.agent.events import approval_event, draft_event
from app.agent.evidence import is_affirmative, is_undo_request
from app.agent.live import LiveSession, data_tools_on, open_live, order_tool, receive_typed_turn
from app.agent.prompt import build_prompt, catalog_block
from app.agent.tools import dispatch_batch, turn_evidence
from app.agent.voice import VoiceSession, voice_lexicon
from app.connectors import wa_followup
from app.connectors.firestore import FirestoreConnector
from app.engine import approvals
from app.engine.claims import error_message, rep_correction
from app.engine.confidence import SpeechEvidence
from app.engine.drafts import OrderEngine
from app.engine.trace import TraceWriter, conversation_detail
from app.limits import LIMITS, session_seconds, start_seconds
from app.mcp.host import McpToolHost
from app.mcp.server import ALLOW
from app.packs import load_pack
from app.tokens import env_token

router = APIRouter()

# Public session ids in use right now (this process; the service runs one instance).
ACTIVE_SESSIONS: set[str] = set()


def _session_used(client: Client, session_id: str) -> bool:
    """True when orders or trace events already carry this session id."""
    for name in ("orders", "trace_events"):
        query = client.collection(name).where(filter=FieldFilter("session_id", "==", session_id))
        if next(iter(query.limit(1).stream()), None) is not None:
            return True
    return False


logger = logging.getLogger(__name__)
REP = "R-01"
PACK = "distributor_orders"
ROUTE = 4
SUBPROTOCOL = "vaaniflow"


def _offered(ws: WebSocket) -> tuple[str, ...]:
    return (
        ws.headers.get("x-demo-token", ""),
        ws.query_params.get("token", ""),
        *(
            protocol.removeprefix(f"{SUBPROTOCOL}.")
            for protocol in ws.scope.get("subprotocols", [])
            if protocol.startswith(f"{SUBPROTOCOL}.")
        ),
    )


def _matches(ws: WebSocket, name: str) -> bool:
    expected = env_token(name)
    return bool(
        expected
        and any(compare_digest(expected.encode(), token.encode()) for token in _offered(ws))
    )


def _authorized(ws: WebSocket) -> bool:
    """DEMO_TOKEN, or the public session token the web page carries (D-95)."""
    return _matches(ws, "DEMO_TOKEN") or _matches(ws, "PUBLIC_SESSION_TOKEN")


def _is_public(ws: WebSocket) -> bool:
    """Opened with the public token alone: these sessions are limited."""
    return _matches(ws, "PUBLIC_SESSION_TOKEN") and not _matches(ws, "DEMO_TOKEN")


def _client_address(ws: WebSocket) -> str:
    """Cloud Run appends the real client address last in X-Forwarded-For."""
    forwarded = ws.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip() or "unknown"
    return ws.client.host if ws.client else "unknown"


def missing_setting() -> str | None:
    """The first required setting the API environment lacks. Firestore is the emulator
    (FIRESTORE_EMULATOR_HOST) or Cloud Firestore in the project named by GCP_PROJECT_ID."""
    if not os.getenv("LIVE_MODEL"):
        return "LIVE_MODEL"
    if not (os.getenv("GCP_PROJECT_ID") or os.getenv("FIRESTORE_EMULATOR_HOST")):
        return "GCP_PROJECT_ID or FIRESTORE_EMULATOR_HOST"
    return None


async def _frame(ws: WebSocket) -> dict:
    try:
        data = await ws.receive_json()
    except (KeyError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


async def _error(ws: WebSocket, code: str, message: str) -> None:
    await ws.send_json({"type": "error", "code": code, "message": message})


class TypedSession:
    def __init__(
        self,
        ws: WebSocket,
        engine: OrderEngine,
        live: LiveSession,
        bridge: ApprovalBridge,
        *,
        mcp: bool = False,
    ) -> None:
        self.ws = ws
        self.engine = engine
        self.live = live
        self.bridge = bridge
        self.shown_readback: tuple[str, int] | None = None
        self.lock = asyncio.Lock()
        self.current_evidence = SpeechEvidence()
        self.host = (
            McpToolHost(engine, gate=self._mcp_gate, evidence=lambda: self.current_evidence)
            if mcp
            else None
        )

    def _mcp_gate(self, name: str, args: dict[str, object]) -> object:
        """A typed yes is handled here, never by the model, so the model may not confirm."""
        if name == "confirm_order":
            return {
                "ok": False,
                "code": "NO_USER_CONFIRMATION",
                "message": "Only the rep's own yes confirms an order.",
                "data": {"next": "Speak the read-back, ask 'Confirm karun?' and wait for the rep."},
            }
        return ALLOW

    async def _agent_text(self, text: str) -> None:
        await self.ws.send_json({"type": "transcript.agent", "text": text, "final": True})
        self.engine.emit_trace(
            self.engine.session_id,
            "speak",
            "agent",
            "agent_text",
            "ok",
            0,
            conversation_detail(text, speaker="agent"),
        )

    async def _order_update(self, data: dict) -> None:
        await self.ws.send_json(
            {
                "type": "order.update",
                "order_id": data["order_id"],
                "status": data["status"],
            }
        )
        if data["status"] == "undone":
            await wa_followup.announce_undo(str(data["order_id"]))

    async def _order_reply(self, tool: str, result: dict) -> str:
        if result["ok"] and result["code"] == "OK":
            data = result["data"]
            await self._order_update(data)
            if tool == "confirm_order":
                return f"Order {data['order_id']} confirmed. Total Rs {data['total']:,}."
        return str(result["message"])

    def _clarification(self, slots: list[dict]) -> str:
        draft = self.engine.draft
        names = {line.sku_id: line.name for line in draft.lines} if draft else {}
        labels = []
        for slot in slots:
            name = names.get(slot.get("sku_id"), "the item")
            if slot["slot"] == "qty":
                labels.append(f"quantity and selling unit for {name}")
            elif slot["slot"] == "sku":
                labels.append(f"product name and size for {name}")
            else:
                labels.append("retailer name")
        return f"Please retype the {', and the '.join(labels)}."

    async def _turn(self, text: str) -> None:
        async with self.lock:
            await self._turn_locked(text)

    async def _turn_locked(self, text: str) -> None:
        draft = self.engine.draft
        is_yes = draft and self.shown_readback == (draft.id, draft.version) and is_affirmative(text)
        if not is_yes:
            # Only a direct yes right after the displayed read-back may confirm it.
            self.shown_readback = None
        self.engine.record_user_turn(text if is_yes else "", heard=text)
        await self.ws.send_json(
            {"type": "transcript.user", "text": text, "lang": "hi-en", "final": True}
        )
        self.engine.emit_trace(
            self.engine.session_id,
            "heard",
            "system",
            "transcript_final",
            "ok",
            0,
            conversation_detail(text, speaker="rep"),
        )
        await self.ws.send_json({"type": "state", "value": "thinking"})
        if is_yes:
            confirmed = await asyncio.to_thread(self.engine.confirm_order, {"rep_confirmed": True})
            await self._agent_text(
                await self._order_reply(
                    "confirm_order",
                    confirmed.model_dump(mode="json"),
                )
            )
            await self.ws.send_json({"type": "state", "value": "listening"})
            return

        if is_undo_request(text):
            # A spoken undo of this session's order does not depend on the model calling the tool.
            undone = await asyncio.to_thread(self.engine.request_undo, text)
            if undone.ok or undone.code in ("UNDO_NOT_ALLOWED", "INTERNAL_ERROR"):
                await self._agent_text(
                    await self._order_reply("undo_order", undone.model_dump(mode="json"))
                )
                await self.ws.send_json({"type": "state", "value": "listening"})
                return
            # Nothing to undo here, or the engine wants a yes first: the model handles the turn.

        evidence = await asyncio.to_thread(turn_evidence, self.engine, text, uuid4().hex)
        self.current_evidence = evidence
        self.engine.hear(evidence)
        await self.live.send_client_content(
            turns=types.Content(role="user", parts=[types.Part(text=text)]),
            turn_complete=True,
        )

        spoken: list[str] = []
        model_text: list[str] = []
        authoritative: str | None = None
        lookup_result: str | None = None
        quantity_ask: str | None = None
        last_status: types.InteractionStatus | None = None
        last_reason: types.TurnCompleteReason | None = None
        tool_count = 0
        draft_edited = False
        readback: tuple[str, int, str] | None = None
        async for message in receive_typed_turn(self.live):
            if message.tool_call:
                responses = []
                calls = message.tool_call.function_calls or []
                batch = await dispatch_batch(
                    self.engine,
                    calls,
                    evidence,
                    caller=self.host.call if self.host else None,
                )
                for call, result in zip(calls, batch, strict=True):
                    tool_count += 1
                    data = result["data"]
                    assert isinstance(data, dict)
                    if call.name in ("update_order", "draft_order"):
                        if result["ok"]:
                            await self.ws.send_json(draft_event(data))
                        if not result["ok"]:
                            authoritative = authoritative or str(result["message"])
                        elif data.get("speak"):
                            readback = (data["draft_id"], data["version"], str(data["speak"]))
                        elif data.get("blocked"):
                            authoritative = "This draft is blocked. " + " ".join(
                                issue["message"]
                                for issue in data["issues"]
                                if issue["tier"] == "T3"
                            )
                        elif data.get("low_confidence_slots"):
                            authoritative = self._clarification(data["low_confidence_slots"])
                        elif data.get("confirm_quantity"):
                            # The model asks, following data.next; this is the fallback.
                            quantity_ask = (
                                f"{', '.join(data['confirm_quantity'])} ki quantity usual se "
                                "kaafi alag hai. Kya yahi quantity chahiye? Dobara bata dijiye."
                            )
                        elif data.get("requires_approval"):
                            reasons = " ".join(issue["message"] for issue in data["issues"])
                            authoritative = (
                                f"Owner approval chahiye. {reasons} Owner se approval maangu?"
                            )
                    elif call.name == "request_approval":
                        if result["ok"]:
                            self.bridge.watch(data["approval_id"])
                            await self.ws.send_json(
                                approval_event(data["approval_id"], data["status"])
                            )
                            authoritative = (
                                f"Owner ko WhatsApp bheja hai ({data['approval_id']}). "
                                "Jawab aate hi bataunga."
                                if data["sent_via"] == "whatsapp"
                                else f"WhatsApp nahi gaya. Owner ERP me {data['approval_id']} "
                                "approve kar sakte hain."
                            )
                        else:
                            authoritative = str(result["message"])
                    elif call.name == "edit_draft_line" and result["ok"]:
                        draft_edited = True
                    elif call.name == "readback":
                        if result["ok"]:
                            readback = (data["draft_id"], data["version"], data["speak"])
                        else:
                            authoritative = authoritative or str(result["message"])
                    elif call.name in ("confirm_order", "undo_order"):
                        authoritative = await self._order_reply(call.name, result)
                    elif call.name == "validate_draft" and result["ok"]:
                        if data["blocked"]:
                            authoritative = "This draft is blocked. " + " ".join(
                                issue["message"]
                                for issue in data["issues"]
                                if issue["tier"] == "T3"
                            )
                        elif data["low_confidence_slots"]:
                            authoritative = self._clarification(data["low_confidence_slots"])
                        elif data["requires_approval"]:
                            authoritative = (
                                "This draft needs owner approval. No order has been placed."
                            )
                    if call.name in ("find_customer", "find_sku"):
                        lookup_result = str(result["message"])
                    responses.append(
                        types.FunctionResponse(id=call.id, name=call.name, response=result)
                    )
                if responses:
                    await self.live.send_tool_response(function_responses=responses)
            content = message.server_content
            if content:
                last_status = content.interaction_status or last_status
                last_reason = content.turn_complete_reason or last_reason
            if content and content.output_transcription and content.output_transcription.text:
                spoken.append(content.output_transcription.text)
            if content and content.model_turn:
                model_text.extend(
                    part.text
                    for part in content.model_turn.parts or []
                    if part.text and not part.thought
                )

        # A same-turn confirm cannot replace an already prepared read-back with bare narration.
        current = self.engine.draft
        validation = current.validation if current else None
        if (
            draft_edited
            and current
            and validation
            and validation.tier == "T1"
            and not validation.low_confidence_slots
            and (readback is None or readback[:2] != (current.id, current.version))
        ):
            refreshed = await asyncio.to_thread(self.engine.readback)
            if refreshed.ok:
                readback = (refreshed.data.draft_id, refreshed.data.version, refreshed.data.speak)
        if readback and current and readback[:2] == (current.id, current.version):
            await self._agent_text(f"{readback[2]} Confirm karun?")
            self.shown_readback = (current.id, current.version)
        elif reply := (
            authoritative or "".join(spoken).strip() or "".join(model_text).strip() or quantity_ask
        ):
            # Engine-written replies are facts; only the model's own words can claim too much.
            own_words = reply not in (authoritative, quantity_ask)
            claim = self.engine.check_claim(reply, evidence.turn_id) if own_words else None
            if claim is None:
                await self._agent_text(reply)
            else:
                await _error(self.ws, "FALSE_COMPLETION_CLAIM", error_message(claim))
                await self._agent_text(rep_correction(claim, self.engine.claims.status))
        else:
            await asyncio.to_thread(
                self.engine.emit_trace,
                self.engine.session_id,
                "error",
                "system",
                "typed_reply_incomplete",
                "warn",
                0,
                {
                    "status": last_status.value if last_status else None,
                    "reason": last_reason.value if last_reason else None,
                    "tool_responses": tool_count,
                },
            )
            if lookup_result:
                await self._agent_text(f"{lookup_result} Gemini ended the turn before replying.")
            else:
                await _error(
                    self.ws,
                    "INTERNAL_ERROR",
                    "Gemini ended the turn without a reply. Please send your message again.",
                )
        await self.ws.send_json({"type": "state", "value": "listening"})

    async def _approval_event(self, event: dict[str, object]) -> None:
        """The owner answered. The engine has already booked or released the order; say so.

        The rep may have started another order since, so this speaks about the order by its ID
        and retailer, and marks the order update as earlier when a newer draft is on screen.
        """
        async with self.lock:
            status = str(event["status"])
            order_id = str(event.get("order_id", ""))
            order_status = str(event.get("order_status", ""))
            name = str(event.get("customer", ""))
            await self.ws.send_json(approval_event(str(event["approval_id"]), status))
            if order_id and order_status in ("confirmed", "rejected"):
                update: dict[str, object] = {
                    "type": "order.update",
                    "order_id": order_id,
                    "status": order_status,
                }
                if self.engine.draft is not None:
                    update["earlier"] = True
                await self.ws.send_json(update)
            total = int(event.get("total") or 0)
            if status == "approved" and order_status == "confirmed":
                await self._agent_text(
                    f"Approval aa gaya. Order {order_id} confirmed, {name}, total Rs {total:,}."
                )
            elif status == "approved":
                await self._agent_text(
                    f"Approval aa gaya, par order {order_id} ({name}) abhi book nahi hua. "
                    "Owner ERP me dekh sakte hain."
                )
            elif status == "released":
                await self._agent_text(
                    f"Order {order_id} ({name}) approve hua tha par book nahi ho paya, "
                    "isliye release kar diya."
                )
            elif status == "expired":
                minutes = int(approvals.TIMEOUT.total_seconds() // 60)
                await self._agent_text(
                    f"Owner ne {minutes} minute me jawab nahi diya. "
                    f"Order {order_id} ({name}) nahi hua."
                )
            else:
                await self._agent_text(
                    f"Owner ne order {order_id} ({name}) reject kar diya. Order nahi hua."
                )

    async def _pump_approvals(self) -> None:
        while True:
            await self._approval_event(await self.bridge.events.get())

    async def run(self) -> None:
        if self.host:
            await self.host.start()
        pump = asyncio.create_task(self._pump_approvals())
        try:
            await self._frames()
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
            if self.host:
                await self.host.stop()

    async def _frames(self) -> None:
        while True:
            frame = await _frame(self.ws)
            if frame.get("type") == "stop":
                return
            if frame.get("type") == "undo":
                args = {key: value for key, value in frame.items() if key != "type"}
                result = await asyncio.to_thread(
                    partial(self.engine.undo_order, args, own_session_only=True)
                )
                if result.ok:
                    await self._order_update(result.data.model_dump(mode="json"))
                else:
                    await _error(self.ws, result.code, result.message)
                continue
            text = frame.get("text")
            if frame.get("type") != "text" or not isinstance(text, str) or not text.strip():
                await _error(self.ws, "INVALID_STATE", "Type a message to use this demo.")
                continue
            await self._turn(text.strip())


@router.websocket("/ws/rep")
async def rep_socket(ws: WebSocket) -> None:
    if not _authorized(ws):
        await ws.close(code=1008)
        return
    try:
        session_id = str(UUID(ws.query_params.get("session_id", "")))
    except ValueError:
        await ws.close(code=1008)
        return
    if ws.query_params.get("rep_id") != REP or ws.query_params.get("pack") != PACK:
        await ws.close(code=1008)
        return
    selected = SUBPROTOCOL if SUBPROTOCOL in ws.scope.get("subprotocols", []) else None
    await ws.accept(subprotocol=selected)

    model = os.getenv("LIVE_MODEL")
    if (missing := missing_setting()) or not model:
        await _error(
            ws,
            "INVALID_STATE",
            f"Set {missing or 'LIVE_MODEL'} in the API environment and restart it.",
        )
        await ws.close(code=1011)
        return
    public = _is_public(ws)
    address = _client_address(ws)
    if public and (refusal := LIMITS.admit(address)):
        await _error(ws, "INVALID_STATE", refusal)
        await ws.close(code=1013)
        return
    client: Client | None = None
    traces: TraceWriter | None = None
    bridge: ApprovalBridge | None = None
    engine: OrderEngine | None = None
    time_limit = asyncio.timeout(session_seconds() if public else None)
    claimed = False
    try:
        try:
            start = await asyncio.wait_for(_frame(ws), start_seconds() if public else None)
        except TimeoutError:
            await _error(ws, "INVALID_STATE", "No start message arrived. Start a new session.")
            await ws.close(code=1008)
            return
        if start.get("type") != "start" or start.get("pack") != PACK or start.get("rep_id") != REP:
            await _error(ws, "INVALID_STATE", "Start the distributor orders demo first.")
            await ws.close(code=1008)
            return
        pack = load_pack(PACK)
        project = os.getenv("GCP_PROJECT_ID") or "demo-no-project"
        client = Client(project=project)
        if public:
            # The session id is all that undo checks, so a visitor must not adopt an id that
            # another session has used or is using (D-100).
            claimed = session_id not in ACTIVE_SESSIONS
            if claimed:
                ACTIVE_SESSIONS.add(session_id)
            if not claimed or await asyncio.to_thread(_session_used, client, session_id):
                await _error(
                    ws, "INVALID_STATE", "This session id is already in use. Start a new session."
                )
                await ws.close(code=1008)
                return
        erp = FirestoreConnector(project, client=client)
        traces = TraceWriter()
        loop = asyncio.get_running_loop()
        bridge = ApprovalBridge(loop, client)
        customers, skus = await asyncio.gather(
            asyncio.to_thread(erp.list_customers),
            asyncio.to_thread(erp.list_skus),
        )
        if not customers or not skus:
            await _error(
                ws,
                "NOT_FOUND",
                "The local Firestore catalog is empty. Seed it with scripts/seed.py and reconnect.",
            )
            await ws.close(code=1011)
            return
        engine = OrderEngine(
            erp,
            pack,
            session_id=session_id,
            draft_id=f"DR-{uuid4().hex}",
            route=ROUTE,
            firestore=client,
            rep_id=REP,
            emit_trace=traces.emit,
            catalog=(customers, skus),
            notify_owner=owner_sender(loop),
            on_approval=bridge.push,
            language=start.get("language", "en"),
        )
        local_customers = [row for row in customers if row.get("route") == ROUTE]
        route_customers = ", ".join(str(row["name"]) for row in local_customers)
        voice = start.get("device") == "voice-preview"
        prompt = build_prompt(
            pack,
            datetime.now(ZoneInfo("Asia/Kolkata")),
            route_customers,
            voice=voice,
            catalog=(
                catalog_block(
                    local_customers, skus, mcp=order_tool() == "mcp", data=data_tools_on()
                )
                if order_tool() in ("slate", "mcp")
                else None
            ),
            mcp=order_tool() == "mcp",
            data=data_tools_on(),
        )
        connection = (
            open_live(model, pack, prompt, voice=True) if voice else open_live(model, pack, prompt)
        )
        async with time_limit, connection as live:
            await ws.send_json(
                {"type": "session.ready", "session_id": session_id, "model": model, "pack": PACK}
            )
            if voice:
                lexicon = voice_lexicon(engine, customers, skus)
                await VoiceSession(
                    ws, engine, live, lexicon, bridge, mcp=order_tool() == "mcp"
                ).run()
            else:
                await TypedSession(ws, engine, live, bridge, mcp=order_tool() == "mcp").run()
        await ws.close()
    except WebSocketDisconnect:
        pass
    except TimeoutError as error:
        if not time_limit.expired():
            logger.warning("Rep session ended (%s: %s)", type(error).__name__, str(error)[:200])
        try:
            await _error(
                ws,
                "INVALID_STATE" if time_limit.expired() else "INTERNAL_ERROR",
                "The demo session time limit was reached. Start a new session."
                if time_limit.expired()
                else "The rep session disconnected.",
            )
            await ws.close(code=1000 if time_limit.expired() else 1011)
        except (WebSocketDisconnect, RuntimeError):
            pass
    except Exception as error:
        logger.warning("Rep session ended (%s: %s)", type(error).__name__, str(error)[:200])
        try:
            await _error(ws, "INTERNAL_ERROR", "The rep session disconnected.")
            await ws.close(code=1011)
        except (WebSocketDisconnect, RuntimeError):
            pass
    finally:
        if claimed:
            ACTIVE_SESSIONS.discard(session_id)
        if public:
            LIMITS.release(address)
        if bridge is not None:
            bridge.close()
        if engine is not None:
            await asyncio.to_thread(engine.close)
        if traces is not None:
            await asyncio.to_thread(traces.close)
        if client is not None:
            await asyncio.to_thread(client.close)
