# VaaniFlow

**Say it, and it's done.** A real-time voice agent that turns one spoken Hinglish sentence into a validated, approved and audited business transaction.

Team Context Overflow. Build with Google Gemini, PS 02: Voice-Driven Agentic Workflow Automation.

Live deployment (Google Cloud Run, Mumbai): https://vaaniflow-495548908906.asia-south1.run.app

## The problem

A field sales rep at an FMCG distributor stands in a shop, writes an order on paper, and someone re-keys it later. Orders go wrong, credit limits are breached after the fact, and the owner finds out too late.

## What it does

A rep says: *"Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do."*

1. The agent (Gemini Live) understands the order, reads it back, and takes corrections by voice ("nahi, atta 25 bag").
2. An engine checks stock, price, credit, duplicates and unusual quantities. The corrected order breaches the retailer's credit limit, so it needs the owner.
3. The owner gets a WhatsApp message and taps Approve or Reject. The rep can already be on the next order.
4. The owner's tap books the order. The owner gets a receipt and the retailer a confirmation, in the language chosen on the rep screen.
5. Every step is in a trace. The rep can say "wapas karo" and the order is undone with a reversal entry; nothing is deleted.

The rep can also ask questions by voice or typing: "SV Road mein kaun baaki hai?", "Gupta ka address?", "Sharma General Store ka last order kya tha?", "sabse bada order kiska hai?". Credit limits, balances, dues and phone numbers are not shared with reps.

## The one rule

**Gemini never writes to a system of record.** The model proposes tool calls. The engine (`services/api/app/engine`) validates them, applies policy, asks for the rep's confirmation or the owner's approval, commits idempotently, and re-reads the record before the agent says "done". No other code path writes business data. A guard blocks the agent from saying an order is placed unless the engine has actually placed it.

## Three screens, one engine

| Route | What it is |
|---|---|
| `/rep` | The rep's voice app. The order appears as a paper challan that gets stamped as it is heard, checked, approved, booked and told. English, Hindi, Tamil, Hinglish and Tanglish. |
| `/trace` | The story of a session in plain words (who spoke, what the engine checked, who approved), with a technical log underneath. |
| `/erp` | DistroOS, a mock distributor back office. It updates live when the agent acts. Owners can approve here as well as on WhatsApp. |

## How it fits together

```
Browser /rep  <-- WebSocket (PCM audio + JSON events) -->  FastAPI gateway (Cloud Run)  <-->  Gemini Live
                                                                   |
                                                       typed tools (thin wrappers)
                                                                   |
                                                                   v
                                  ENGINE: drafts, validation, policy, confidence, commit, undo, approvals, trace
                                                                   |
                              +------------------------------------+-----------------+
                          Firestore (DistroOS mock ERP)       WhatsApp Cloud API     Trace events
```

- **Voice agent:** raw `google-genai` Live client; the model ID comes from the `LIVE_MODEL` environment variable.
- **Tools:** order tools build one draft per session. Read tools answer questions. With `DATA_TOOLS=on`, two general read tools (`describe_data`, `query_data`) replace the narrow lookups: the model picks the entity, filters and fields, and the engine checks them against a declared field list and refuses restricted data (D-94).
- **Policy:** tiers T0 to T3, from clean to blocked, per `docs/POLICY_RULES.md`. Action Packs (`packs/`) hold the vocabulary, policy and tool list, so a second workflow (Delivery and COD) is a new pack, not new engine code.
- **Ops agent:** a read-only ADK agent summarises orders and pending approvals through an MCP server. It cannot approve or change anything.
- **Interfaces:** `contracts/` freezes the tool, WebSocket and Firestore schemas.

More detail: `docs/ARCHITECTURE.md`, `docs/MCP_ARCHITECTURE.md`, `docs/POLICY_RULES.md`, and every design choice with its reason in `docs/DECISIONS.md`.

## What is real and what is mocked

- **Real:** the Gemini Live voice session, the engine, Firestore, the Cloud Run deployment, and WhatsApp messages through the WhatsApp Cloud API.
- **Mocked:** DistroOS is a mock ERP behind an `ErpConnector` interface. A Tally or Zoho adapter would replace it. All data is synthetic (`docs/SEED_DATA.md`).
- **Not native-reviewed:** the Hindi, Tamil, Hinglish and Tanglish wording on screen and in WhatsApp messages.
- **WhatsApp:** messages are free-form text and buttons, so the owner's number must have messaged the sender in the last 24 hours (`docs/DEMO_SCRIPT.md`).

## Measured

- Typed test of the whole path (`scripts/golden_path.py`): order, correction that breaches credit, owner approval, booking, stock and credit change, undo with numbers restored. Checks are computed from the session's own events and from Firestore.
- Judge-question probe (`scripts/query_probe.py`, answers scored against Firestore): the narrow tools answered 10 of 17, the general data tools 17 of 17 (median turn 4.7 s typed).
- Voice latency from the earlier spike: about 0.6 s from speech end to first audio on a real microphone (`docs/DECISIONS.md`, D-22).
- Tests: 843 backend tests (`cd services/api && uv run pytest`) and the web tests (`cd apps/web && npm test`).

## Run it locally

Pinned: Python 3.12, uv, Node 24.

```bash
cp .env.example .env            # then fill in the values it lists (git-ignored, never commit it)
cd services/api && uv sync
firebase emulators:start --only firestore
cd services/api && uv run python ../../scripts/seed.py --reset
cd services/api && uv run uvicorn app.main:app --port 8080 --env-file ../../.env
cd apps/web && npm install && npm run dev      # http://localhost:5173/rep  /trace  /erp
```

Details, the WhatsApp setup and the Cloud Run deployment are in `docs/SETUP.md` and `docs/DEPLOY.md`. The demo script is `docs/DEMO_SCRIPT.md`.

## Repository layout

```
contracts/    frozen interfaces: tools, WebSocket protocol, Firestore schema
packs/        Action Packs: distributor_orders, delivery_cod
services/api/ FastAPI gateway, voice agent, engine, connectors, tests
apps/web/     React + Vite + TypeScript: /rep, /trace, /erp
scripts/      seed, replay, golden path, MCP replay, query probe
docs/         product, architecture, decisions, policy, test plan, demo script
```
