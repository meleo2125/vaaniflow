# CLAUDE.md: VaaniFlow (Team Context Overflow)

Read this file first, then `docs/DECISIONS.md`, then the doc for your work package in `docs/PLAN.md`.
Do not re-decide anything listed in `docs/DECISIONS.md`. If something is missing, ask the human, then add it there.

## What we are building
VaaniFlow: a real-time voice agent (Gemini Live API + ADK) that turns a spoken Hinglish instruction into a completed,
audited business transaction. Demo vertical: FMCG distributor field sales (a rep speaks an order at a retailer's shop).
Hackathon: Build with Google Gemini, PS 02 "Voice-Driven Agentic Workflow Automation". Prototype + 1-2 minute demo video are due 6 Dec 2026, 11:59 PM IST.

## The one rule that matters
**Gemini never writes to a system of record.** The model proposes tool calls. The engine (`services/api/app/engine`)
validates them, applies policy, asks for confirmation or human approval, commits idempotently, and re-reads the record
before the agent says "done". Every write goes through `engine.commit_*`. No other code path may write to Firestore business collections.

## Repo layout
```
CLAUDE.md
docs/            PRD, ARCHITECTURE, PLAN, POLICY_RULES, AGENT_PROMPT, DEMO_SCRIPT, SETUP, TEST_PLAN, SEED_DATA, DECISIONS, SOCIAL_PLAN, KICKOFF, CLAUDE_CODE_SETUP
contracts/       tools.json, ws_protocol.md, firestore_schema.md   <- frozen interfaces, change only via a PR that updates the contract first
packs/           distributor_orders/pack.yaml, delivery_cod/pack.yaml
services/api/    Python 3.12, FastAPI, google-adk, google-genai, firebase-admin, httpx, rapidfuzz, pydantic, pytest
  app/main.py            FastAPI app, routes, WebSocket gateway
  app/agent/             ADK Live agent: prompt, tools (thin wrappers over engine), session handling
  app/engine/            drafts, validation, policy, confidence, commit, undo, approvals, idempotency, trace emitter
  app/connectors/        firestore (DistroOS mock ERP), whatsapp (Cloud API + webhook), tts (voice summary)
  app/packs/             pack loader (YAML -> tool registry + policy + lexicon)
  tests/                 unit + replay tests
apps/web/        React + Vite + TypeScript. Routes: /rep (voice app), /trace (glass-box), /erp (DistroOS)
seed/            seed generator and fixtures (see docs/SEED_DATA.md)
scripts/         replay.py (feed WAV into the gateway), seed.py, noise_mix.py
```

## Ownership (to avoid merge conflicts when 3 Claude Code sessions run in parallel)
- Person A (voice + agent): `services/api/app/agent`, `packs/`, `docs/AGENT_PROMPT.md`
- Person B (engine + integrations): `services/api/app/engine`, `app/connectors`, `contracts/firestore_schema.md`
- Person C (clients): `apps/web`, `scripts/`
- Shared and frozen: `contracts/*`. Change a contract only in its own small PR, then notify the others.

## Conventions
- Python: type hints everywhere, pydantic models for every tool input/output, `ruff` + `pytest`. Async by default in the gateway and agent.
- TypeScript: strict mode. Firestore listeners for live views. No UI library beyond what is already in `package.json`; plain CSS is fine.
- Money: integer INR rupees. Quantities: integers. Time: UTC ISO-8601 in storage, IST in UI.
- IDs: `C-001` customers, `SKU-ATTA-10` SKUs, `A-1042` orders, `AP-0007` approvals, `R-01` reps, `O-01` owner, `D-01` drivers.
- Every engine action emits a trace event (`contracts/firestore_schema.md#trace_events`). If it is not in the trace, it did not happen.
- Model name comes from env `LIVE_MODEL`. Never hard-code a model ID. Switch AI Studio vs Cloud with `GOOGLE_GENAI_USE_VERTEXAI` (see `docs/SETUP.md`).
- Secrets only in `.env` (git-ignored) or Secret Manager. Never commit tokens, phone numbers or keys.
- Data is synthetic. Never use employer, client or real customer data.
- Commits: small, imperative, one concern each. Branch per work package: `wp-<id>-<slug>`.
- Commit messages and PR descriptions contain no AI attribution. Omit `Co-Authored-By` lines naming an AI tool, `Claude-Session` lines, `Generated with` lines, and session links. The human committer is the author.

## Working style (applies to every session)
- Think before coding: state assumptions, and ask when a requirement is ambiguous instead of guessing.
- Simplest thing that meets the acceptance criteria. No extra abstractions, options or features that the work package does not list.
- Surgical changes: touch only what the work package needs. No drive-by refactors or reformatting of other files.
- Goal-driven: turn the task into a checkable goal (a failing test, a trace event, a number in Firestore), loop until it passes, then stop.

## Tooling (use these, do not guess)
- Before writing any Live API, gateway or audio code: consult the `gemini-live-api-dev` skill. For SDK/model questions: `gemini-api-dev`. For ADK code: the ADK skills and the `adk-docs` MCP server. For library docs: `context7`.
- Skill or doc says one model ID, `docs/DECISIONS.md` says another: DECISIONS wins. Model IDs change often, verify with the models list in spike SP1.
- Slash skills in this repo: `/start-work-package`, `/verify-golden-path`, `/record-decision`. Subagents: `engine-reviewer` (after engine changes), `voice-tester` (after prompt/model/gateway changes).
- Hooks run ruff after Python edits and warn when business collections are written outside `app/engine`. Treat that warning as a bug.
- Setup for a new teammate: `docs/CLAUDE_CODE_SETUP.md`.

## Definition of done (for any work package)
1. Acceptance criteria in `docs/PLAN.md` pass.
2. Works end to end on the "golden path" in `docs/DEMO_SCRIPT.md`, not only in unit tests.
3. Trace events visible in `/trace`.
4. No contract drift: code matches `contracts/`.
5. A line added to `docs/PLAN.md` status table.

## When stuck
Timebox a blocker to 90 minutes. Then use the documented fallback in `docs/PLAN.md` (each spike and risky package lists one) and record the decision in `docs/DECISIONS.md`.
Never silently expand scope. The cut list in `docs/PRD.md` is binding.

## Commands (verified working on 28 Nov 2026)
Pinned: Python 3.12, uv 0.13.10, ruff 0.17.6 (also installed as a uv tool), Node 24.18.0, npm 11.16.0.
API (`services/api/uv.lock`): fastapi 0.165.0, uvicorn 0.54.0, google-adk 2.15.1, google-genai 2.34.0, firebase-admin 7.8.0, httpx 0.28.1, rapidfuzz 3.14.6, pydantic 2.14.4, pydantic-settings 2.16.3, pyyaml 6.0.4, pytest 9.2.0, pytest-asyncio 1.5.0.
Web (`apps/web/package-lock.json`): react 19.3.1, react-dom 19.3.1, react-router-dom 7.18.7, vite 8.4.0, typescript 7.0.2.
```
cd services/api && uv sync                                   # install deps
cd services/api && uv run uvicorn app.main:app --reload --port 8080   # GET http://localhost:8080/health -> {"status":"ok"}
cd services/api && uv run pytest
cd services/api && uv run ruff check . && uv run ruff format --check .
cd apps/web && npm install && npm run dev      # http://localhost:5173/rep  /trace  /erp
cd apps/web && npm run build                   # tsc -b && vite build
firebase emulators:start --only firestore      # local Firestore, see docs/SETUP.md
cd services/api && uv run python ../../scripts/seed.py --reset    # stub: prints "not implemented" until WP-1.1
cd services/api && uv run python ../../scripts/replay.py tests/audio/order_01.wav --noise assets/noise/bazaar.wav --snr 10   # stub until WP-5.3
```
Scripts run from `services/api` so they use its virtualenv. Copy `.env.example` to `.env` once (git-ignored).
