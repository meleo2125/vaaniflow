# ARCHITECTURE

## 1. Shape
One Python service (`services/api`) + one React app (`apps/web`) + Firestore + WhatsApp Cloud API. Deployed as one Cloud Run service
(API + WebSocket) and static hosting for the web app (Firebase Hosting or served by FastAPI).

```
Rep phone (/rep, React PWA)
   mic -> AudioWorklet 16 kHz PCM16 mono  --WS /ws/rep-->  Gateway (FastAPI)
   <- PCM16 24 kHz audio + JSON events                        |
                                                     ADK Live agent (bidi) <-> Gemini Live API (LIVE_MODEL)
                                                              | function calls (typed tools)
                                                         ENGINE (policy, drafts, confidence, commit, undo, approvals, trace)
                                                              |
                          +-------------------+---------------+-----------------+
                       Firestore (DistroOS)   WhatsApp Cloud API            Trace events (Firestore)
                       customers skus orders   owner approvals (buttons)      -> /trace listens live
                       ledger stock approvals  retailer confirmations         
   /erp (DistroOS) and /trace listen to Firestore directly (read-only). All writes go through the API.
```

## 2. Components
**Gateway (`app/main.py`, `app/gateway.py`)**
- `GET /health`, `WS /ws/rep?session_id=...&rep_id=R-01&pack=distributor_orders`
- Auth: shared `DEMO_TOKEN` query param or header. No user accounts.
- Pumps audio client -> agent and agent -> client, forwards JSON events (see `contracts/ws_protocol.md`).
- Measures `first_audio_ms`: client sends `speech_end` (energy VAD) with a timestamp; gateway timestamps the first outbound audio chunk after it.
- Handles `interrupted` events from the Live API: tells the client to flush its playback queue immediately.

**Agent (`app/agent/`)**
- ADK `LlmAgent` with a Live model from env `LIVE_MODEL`, run through `Runner.run_live` with a `LiveRequestQueue`.
- RunConfig: audio response modality, input + output audio transcription ON, voice from pack, session resumption ON if supported.
- System prompt: `docs/AGENT_PROMPT.md` + pack persona. Tools: thin wrappers in `app/agent/tools.py` that call engine functions and return the engine's structured result. No business logic in tools.
- **Async injection**: when the engine resolves something while the user is silent (approval granted/rejected), it sends a text event into the live session ("SYSTEM EVENT: approval AP-0007 approved by Anand") so the agent speaks proactively. See `app/agent/inject.py`.
- Provisional choice: ADK bidi on Cloud Run. Fallback: raw `google-genai` Live client. Decided by spike SP1 (see PLAN).

**Engine (`app/engine/`)**: the only code allowed to write business data.
- `drafts.py`: draft state machine and versioning.
- `validate.py`: parallel checks (stock, price, credit, duplicate, customer status) -> issues with tiers.
- `policy.py`: loads pack policy, maps issues to tier T0..T3 (see `docs/POLICY_RULES.md`).
- `confidence.py`: per-slot confidence from entity match score, transcript vs tool-arg agreement, history plausibility, client noise level. Drives re-ask.
- `commit.py`: Firestore transaction: idempotency key, stock check + decrement, order doc, ledger debit, trace event. Post-commit hooks (WhatsApp confirmation).
- `undo.py`: reversal entries (never deletes).
- `approvals.py`: create approval, send WhatsApp interactive message, handle webhook reply or `/erp` click, resolve, inject event into the session.
- `trace.py`: `emit(session_id, kind, actor, name, status, latency_ms, detail)`.

**Connectors (`app/connectors/`)**
- `firestore.py`: DistroOS data access (mock ERP). Interface `ErpConnector` so a real Tally/Zoho adapter can replace it.
- `whatsapp.py`: send text, interactive buttons, audio; verify and parse webhook.
- `tts.py` (SHOULD): short voice summary for the owner, converted to OGG/Opus with ffmpeg.

**Web (`apps/web`)**
- `/rep`: start/stop, waveform, live transcript with language tag, draft card with slot confidence chips, noise meter, first-audio latency chip, Undo button.
- `/trace`: live timeline for the selected session (kinds: heard, tool_call, tool_result, policy, human_gate, commit, speak, error), actor chips (agent / rule / human), per-step ms, cost this order.
- `/erp`: DistroOS. Tabs: Orders, Customers and ledger, Inventory, Approvals, Deliveries. Row flash on change (Firestore `onSnapshot`).

## 3. Key flows
**Order flow (golden path)**: see `docs/PRD.md` section 4. Draft states: `collecting -> validated -> awaiting_approval? -> approved? -> readback_pending -> committed | cancelled`. Committed orders may become `undone`.

**Read-back enforcement**: `confirm_order` is rejected by the engine unless (a) a `readback` tool call happened for the current draft version, and (b) at least one user turn (input transcription) arrived after that read-back, and (c) the tool arg `rep_confirmed` is true. Any draft edit invalidates the read-back.

**Idempotent commit**: key = `sha256(session_id + draft_id + draft_version)`. Same key twice returns the same order, writes nothing.

**Approval flow**: `request_approval` -> order doc created as `pending_approval` with stock soft-reserved, no ledger entry -> WhatsApp interactive message to owner (fallback: pending row in `/erp` Approvals) -> reply via webhook `POST /webhooks/whatsapp` or `POST /api/approvals/{id}/resolve` -> engine resolves (approve: status stays pending until the final read-back and `confirm_order`, which posts the ledger; reject: releases the reserve) -> injects event into the live session.

**Confidence-driven re-ask**: `validate_draft` also returns `low_confidence_slots`. The agent prompt requires it to re-ask only those slots, using digits spelled out ("pachaas ya paanch?"). Scoring formula, weights and the 0.70 threshold are in `docs/POLICY_RULES.md` (single source of truth).

**Trace**: every tool call, policy decision, human gate, commit and spoken line emits an event with latency. `/trace` is a pure Firestore listener.

## 4. Gemini Enterprise alignment
- Core: ADK + Gemini Live on the Gemini Enterprise Agent Platform (Google Cloud). Local dev may use AI Studio via env switch.
- Conditional (S6): an ADK text "Ops agent" (`list_pending_approvals`, `get_order`, `approve`, `reject`, `credit_exposure`) hosted on Agent Runtime and registered in the Gemini Enterprise app. Same engine and policy. The voice agent itself is not registered there (registered agents are text chat).

## 5. Environments
- Local: FastAPI + Vite + Firestore emulator + cloudflared/ngrok tunnel for WhatsApp webhook.
- Cloud: Cloud Run (API), Firestore (Native mode), Secret Manager, Cloud Logging. Region: `asia-south1` if the Live model is available there, else the closest supported region (check in spike SP1).

## 6. Failure behavior (must be handled, they will happen in the demo)
- Live session drops: gateway reconnects with session resumption or restarts the session and re-injects the current draft as context. Client shows "reconnecting".
- WhatsApp fails: approvals still resolvable in `/erp` Approvals. Agent says so.
- Tool error: agent says it could not complete, never claims success. Engine returns `{ok:false, code, message}`.
- Silence or noise: after 8 s of no speech the agent asks once, then idles.
