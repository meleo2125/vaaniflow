"""REST endpoints from contracts/ws_protocol.md: owner approval in the ERP and demo reset."""

import asyncio
import logging
import os
from hmac import compare_digest
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from google.genai import errors as genai_errors
from pydantic import BaseModel, Field

from app.connectors import wa_followup
from app.engine import approvals
from app.engine.seed import commit_seed
from app.tokens import env_token

logger = logging.getLogger(__name__)
OWNER = "O-01"
router = APIRouter(prefix="/api")


def require_token(x_demo_token: str = Header(default="")) -> None:
    expected = env_token("DEMO_TOKEN")
    if not expected or not compare_digest(expected.encode(), x_demo_token.encode()):
        raise HTTPException(status_code=401)


def require_owner(x_owner_token: str = Header(default="")) -> None:
    """The owner's own credential. The rep's DEMO_TOKEN must not approve the rep's own order."""
    expected = env_token("OWNER_TOKEN")
    if not expected or not compare_digest(expected.encode(), x_owner_token.encode()):
        raise HTTPException(status_code=401)


def demo_approval() -> bool:
    """Demo deployments let a visitor approve on the DistroOS screen without the owner token.
    Off unless DEMO_OWNER_APPROVAL is exactly "true". Only the approval endpoint honours it."""
    return os.getenv("DEMO_OWNER_APPROVAL") == "true"


def require_owner_or_demo(x_owner_token: str = Header(default="")) -> None:
    if not demo_approval():
        require_owner(x_owner_token)


class Resolution(BaseModel):
    decision: Literal["approve", "reject"]
    by: str


# The engine's own codes: OK, ALREADY_RESOLVED, EXPIRED, NOT_FOUND.
_STATUS = {"OK": 200, "ALREADY_RESOLVED": 409, "EXPIRED": 409, "NOT_FOUND": 404}


@router.get("/web-config")
async def web_config() -> dict[str, str]:
    """What the browser needs to read Firestore. Public identifiers only, never a secret."""
    emulator = os.getenv("FIRESTORE_EMULATOR_HOST")
    config = {"projectId": os.getenv("GCP_PROJECT_ID") or "demo-no-project"}
    if emulator:
        config["emulatorHost"] = emulator
    elif key := os.getenv("FIREBASE_WEB_API_KEY"):
        config["apiKey"] = key
    if demo_approval():
        config["demoApproval"] = "true"
    if public := env_token("PUBLIC_SESSION_TOKEN"):
        config["sessionToken"] = public  # public by design: opens limited rep sessions only (D-95)
    return config


@router.post("/approvals/{approval_id}/resolve", dependencies=[Depends(require_owner_or_demo)])
async def resolve(approval_id: str, body: Resolution) -> JSONResponse:
    if body.by != OWNER:
        raise HTTPException(status_code=403, detail="Only the owner resolves approvals")
    code = await asyncio.to_thread(
        approvals.resolve_approval, approval_id, body.decision, via="erp"
    )
    if code in ("OK", "EXPIRED"):
        await wa_followup.announce(approval_id)
    content = {"code": code} | ({"decision": body.decision} if code == "OK" else {})
    return JSONResponse(content, status_code=_STATUS[code])


@router.post("/seed/reset", dependencies=[Depends(require_token)])
async def reset() -> dict[str, dict[str, int]]:
    """Dev only: off unless ALLOW_SEED_RESET=true. Replaces demo business data with the baseline."""
    if os.getenv("ALLOW_SEED_RESET", "").lower() != "true":
        raise HTTPException(status_code=404)
    project = os.getenv("GCP_PROJECT_ID") or "demo-no-project"
    remote = not os.getenv("FIRESTORE_EMULATOR_HOST")
    try:
        counts = await asyncio.to_thread(commit_seed, project, reset=True, allow_remote=remote)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"seeded": counts}


class OpsQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@router.post("/ops/ask", dependencies=[Depends(require_owner)])
async def ops_ask(body: OpsQuestion) -> dict[str, object]:
    """The read-only Ops agent (S6). It reads through /mcp/ops and can change nothing."""
    from app.ops.agent import OpsNotConfigured, OpsUnavailable, ask_ops

    try:
        answer = await asyncio.wait_for(ask_ops(body.question), timeout=90)
    except OpsNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OpsUnavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="The Ops agent timed out") from exc
    except genai_errors.APIError as exc:
        logger.warning("The Ops agent's model call failed with HTTP %s", exc.code)
        raise HTTPException(
            status_code=502, detail=f"The model service failed (HTTP {exc.code}). Try again."
        ) from exc
    except Exception as exc:
        logger.exception("The Ops agent failed")
        raise HTTPException(status_code=502, detail="The Ops agent failed") from exc
    return {"answer": answer.text, "tools": answer.tools}
