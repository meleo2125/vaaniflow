"""WhatsApp Cloud API sender and signed approval webhook for SP2."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.engine import approvals

router = APIRouter()
logger = logging.getLogger(__name__)
approval_pattern = re.compile(r"AP-[0-9]{4,8}")
# The spike runs one worker. A restart clears webhook deduplication.
seen_messages: set[str] = set()
_seen_lock = threading.Lock()
safe_window_error_text = {
    "Re-engagement message",
    "(#131047) Re-engagement message",
    "Message failed to send because more than 24 hours have passed "
    "since the customer last replied to this number.",
}


class WhatsAppError(RuntimeError):
    """A Cloud API failure safe to display in the spike runner."""


def normalize_phone(phone: str) -> str:
    digits = phone.translate(str.maketrans("", "", "+ -"))
    if not re.fullmatch(r"[1-9][0-9]{6,14}", digits):
        raise WhatsAppError("Expected an international WhatsApp phone number.")
    return digits


def mask_phone(phone: str) -> str:
    digits = normalize_phone(phone)
    prefix = "91" if digits.startswith("91") else digits[:1]
    return f"+{prefix}*****{digits[-4:]}"


def message_key(message_id: str) -> str:
    return hashlib.sha256(message_id.encode()).hexdigest()


def safe_error(error: dict[str, Any]) -> dict[str, Any]:
    # Meta error fields may echo private request data. Only expose known fixed text.
    code = error.get("code")
    result = {"code": code if type(code) is int else None}
    if code == 131047:
        fields = {key: error.get(key) for key in ("title", "message")}
        data = error.get("error_data")
        if isinstance(data, dict):
            fields["details"] = data.get("details")
        result.update(
            {
                key: value
                for key, value in fields.items()
                if isinstance(value, str) and value in safe_window_error_text
            }
        )
    return result


async def _send(to: str, message: dict[str, Any]) -> str:
    phone_id = os.getenv("WA_PHONE_NUMBER_ID", "")
    token = os.getenv("WA_ACCESS_TOKEN")
    if not phone_id:
        raise WhatsAppError("WA_PHONE_NUMBER_ID is missing. Find it in WhatsApp → API Setup.")
    if not phone_id.isascii() or not phone_id.isdecimal():
        raise WhatsAppError("WA_PHONE_NUMBER_ID must be the numeric Phone number ID in API Setup.")
    if not token:
        raise WhatsAppError("WA_ACCESS_TOKEN is missing. Generate it in WhatsApp → API Setup.")

    recipient = normalize_phone(to)
    payload = {"messaging_product": "whatsapp", "to": recipient, **message}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"https://graph.facebook.com/v27.0/{phone_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
    except httpx.RequestError as exc:
        raise WhatsAppError(f"Meta Graph API request failed ({type(exc).__name__}).") from None
    try:
        data = response.json()
        if response.is_error:
            raise WhatsAppError(f"Meta HTTP {response.status_code} {safe_error(data['error'])}")
        message_id = data["messages"][0]["id"]
        if not isinstance(message_id, str) or not message_id:
            raise ValueError
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise WhatsAppError(
            f"Unexpected Meta Graph API response (HTTP {response.status_code})."
        ) from None
    logger.info("WhatsApp send accepted for %s", mask_phone(recipient))
    return message_id


async def send_text(to: str, text: str) -> str:
    return await _send(to, {"type": "text", "text": {"body": text}})


async def send_approval_buttons(to: str, approval_id: str, summary_text: str) -> str:
    if not approval_pattern.fullmatch(approval_id):
        raise WhatsAppError("Expected an approval ID such as AP-0007.")
    buttons = [
        {"type": "reply", "reply": {"id": f"{title.lower()}:{approval_id}", "title": title}}
        for title in ("Approve", "Reject")
    ]
    return await _send(
        to,
        {
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": summary_text},
                "action": {"buttons": buttons},
            },
        },
    )


def _values(payload: Any) -> Iterator[dict[str, Any]]:
    if not isinstance(payload, dict):
        return
    for entry in _objects(payload.get("entry")):
        for change in _objects(entry.get("changes")):
            value = change.get("value")
            if change.get("field") == "messages" and isinstance(value, dict):
                yield value


def _objects(items: Any) -> Iterator[dict[str, Any]]:
    if isinstance(items, list):
        yield from (item for item in items if isinstance(item, dict))


def _button_reply(message: dict[str, Any]) -> tuple[str, approvals.Decision] | None:
    interactive = message.get("interactive")
    if message.get("type") != "interactive" or not isinstance(interactive, dict):
        return None
    reply = interactive.get("button_reply")
    if interactive.get("type") != "button_reply" or not isinstance(reply, dict):
        return None
    reply_id = reply.get("id")
    if not isinstance(reply_id, str):
        return None
    decision, _, approval_id = reply_id.partition(":")
    if decision in ("approve", "reject") and approval_pattern.fullmatch(approval_id):
        return approval_id, decision
    return None


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
async def verify_webhook(request: Request) -> str:
    query = request.query_params
    expected = os.getenv("WA_VERIFY_TOKEN")
    actual = query.get("hub.verify_token", "")
    challenge = query.get("hub.challenge")
    if (
        expected
        and query.get("hub.mode") == "subscribe"
        and challenge is not None
        and hmac.compare_digest(expected.encode(), actual.encode())
    ):
        return challenge
    raise HTTPException(status_code=403)


@router.post("/webhooks/whatsapp")
async def receive_webhook(request: Request) -> dict[str, bool]:
    received_at = time.time()
    body = await request.body()
    secret = os.getenv("WA_APP_SECRET")
    signature = request.headers.get("X-Hub-Signature-256", "")
    if not secret:
        logger.warning("WhatsApp webhook rejected because WA_APP_SECRET is unset")
        raise HTTPException(status_code=403)
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        logger.warning(
            "WhatsApp webhook rejected because the signature is %s",
            "invalid" if signature else "missing",
        )
        raise HTTPException(status_code=403)
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        raise HTTPException(status_code=400) from None

    for value in _values(payload):
        for message in _objects(value.get("messages")):
            resolved = await asyncio.to_thread(_resolve_button, message, received_at)
            if resolved:
                from app.connectors import wa_followup  # imports this module: not at the top

                await wa_followup.announce(resolved)
        # Delivery events never resolve approvals. Keep only failure diagnostics for SP2.
        for status in _objects(value.get("statuses")):
            outbound_id = status.get("id")
            if status.get("status") == "failed" and isinstance(outbound_id, str):
                for error in _objects(status.get("errors")):
                    event = {"message_key": message_key(outbound_id), **safe_error(error)}
                    logger.info("wa_delivery_failed %s", json.dumps(event))
    return {"ok": True}


def _resolve_button(message: dict[str, Any], received_at: float) -> str | None:
    """Apply an owner's button tap. Returns the approval ID when this tap decided it."""
    result = _button_reply(message)
    message_id = message.get("id")
    if result is None or not isinstance(message_id, str) or not message_id:
        return None
    owner = os.getenv("OWNER_WHATSAPP")
    if not owner:
        logger.warning("WhatsApp button reply ignored because OWNER_WHATSAPP is unset")
        return None
    try:
        owner_digits = normalize_phone(owner)
    except WhatsAppError:
        logger.warning("WhatsApp button reply ignored because OWNER_WHATSAPP is invalid")
        return None
    if message.get("from") != owner_digits:
        logger.warning("WhatsApp button reply ignored because the sender does not match the owner")
        return None
    with _seen_lock:  # a message delivered twice at once must resolve (and announce) once
        if message_id in seen_messages:
            return None
        seen_messages.add(message_id)
    approval_id, decision = result
    try:
        code = approvals.resolve_approval(approval_id, decision, via="whatsapp")
    except Exception:
        seen_messages.discard(message_id)  # a crash leaves the approval open: allow a resend
        raise
    try:
        timestamp = int(message.get("timestamp"))
    except (TypeError, ValueError):
        return approval_id if code in ("OK", "EXPIRED") else None
    logger.info("wa_webhook_age_ms %s %d", approval_id, (received_at - timestamp) * 1000)
    return approval_id if code in ("OK", "EXPIRED") else None
