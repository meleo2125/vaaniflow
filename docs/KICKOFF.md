# KICKOFF: how to start each Claude Code session

Open the repo root in Claude Code. It reads `CLAUDE.md` automatically. Use one session per person, each in its own git branch `wp-<id>-<slug>`.
Paste the matching prompt, then let it work. Do not skip the levels in `docs/PLAN.md`.

## Before anything: every person runs once
```
bash scripts/setup_claude_code.sh      # plugins, language servers, Google skills (see docs/CLAUDE_CODE_SETUP.md)
```
Then start `claude`, check `/plugin`, `/mcp`, and that `/start-work-package` exists.

## First session (any one person): scaffold
```
Read CLAUDE.md, docs/PLAN.md, docs/ARCHITECTURE.md and contracts/. Scaffold services/api (uv, FastAPI, pytest, ruff) and apps/web (Vite React TS) exactly as in CLAUDE.md repo layout,
create .env from .env.example, add a Dockerfile for services/api, and commit. Do not implement features yet. Update CLAUDE.md "Commands" with the exact working commands.
```

## Person A (voice + agent): SP1 voice spike
```
Do spike SP1 from docs/PLAN.md. Minimal FastAPI websocket + a plain HTML page. Prove mic -> Live model -> spoken reply -> one tool call -> barge-in.
Try ADK run_live first, raw google-genai Live second. Try the model IDs listed in SETUP.md / PLAN.md and report which work in AI Studio and on Vertex, which region, measured first-audio latency, session limit.
Write the findings into docs/DECISIONS.md (new D-numbers). Stop after the acceptance criteria pass.
```

## Person B (engine + integrations): L1 and L2
```
Implement WP-1.1, WP-1.2, WP-2.1, WP-2.2 from docs/PLAN.md. Source of truth: contracts/tools.json, contracts/firestore_schema.md, docs/POLICY_RULES.md, docs/SEED_DATA.md.
Write the tests U-01..U-30 from docs/TEST_PLAN.md first, then the code. Engine only, no model calls. Only the engine writes business collections.
```

## Person B: SP2 WhatsApp spike
```
Do spike SP2 from docs/PLAN.md following docs/SETUP.md section 5. Build scripts/wa_test.py and the webhook GET/POST handlers with signature verification. Report what blocked you.
```

## Person C (clients): SP3 then L1.4 and L3
```
Do spike SP3 from docs/PLAN.md, then WP-1.4. Then WP-3.2 and WP-3.3 using contracts/ws_protocol.md and contracts/firestore_schema.md. Mock the server events with a local fake until the gateway exists.
Design: mobile-first /rep, dark navy 0F1226 with lime C7F432 accents, coral FF6B57 for warnings, cream F4F1E8 text areas (matches the idea deck).
```

## Every session, before finishing
```
Run the tests, check the golden path steps affected by your work in docs/DEMO_SCRIPT.md, update the status table in docs/PLAN.md, and list anything that needs a decision in docs/DECISIONS.md under Open questions.
```

## When the organisers reply (human)
1. Paste their answer into `docs/DECISIONS.md` D-11 / OQ-1.
2. Decide S6 (Ops agent) in or out.
3. Update slide 9 of the idea deck (ask Claude, it has the build script).
