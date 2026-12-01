"""REST endpoints from contracts/ws_protocol.md: owner approval in the ERP and demo reset."""

import asyncio
import os
from hmac import compare_digest
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.engine import approvals
from app.engine.seed import commit_seed

OWNER = "O-01"
router = APIRouter(prefix="/api")


def require_token(x_demo_token: str = Header(default="")) -> None:
    expected = os.getenv("DEMO_TOKEN")
    if not expected or not compare_digest(expected.encode(), x_demo_token.encode()):
        raise HTTPException(status_code=401)


def require_owner(x_owner_token: str = Header(default="")) -> None:
    """The owner's own credential. The rep's DEMO_TOKEN must not approve the rep's own order."""
    expected = os.getenv("OWNER_TOKEN")
    if not expected or not compare_digest(expected.encode(), x_owner_token.encode()):
        raise HTTPException(status_code=401)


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
    return config


@router.post("/approvals/{approval_id}/resolve", dependencies=[Depends(require_owner)])
async def resolve(approval_id: str, body: Resolution) -> JSONResponse:
    if body.by != OWNER:
        raise HTTPException(status_code=403, detail="Only the owner resolves approvals")
    code = await asyncio.to_thread(
        approvals.resolve_approval, approval_id, body.decision, via="erp"
    )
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
