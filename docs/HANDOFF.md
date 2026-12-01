# HANDOFF

Single coding agent from 1 Dec 2026. Deadline: prototype and 1-2 minute demo video, **6 Dec 2026, 11:59 PM IST**.
Update this file after every stage. If context runs short, update it before stopping.

## Standing rules (from the owner)
- The model never writes to a system of record. `contracts/` changes only through approved additive PRs.
- Never read, print or commit `.env` or any secret. Synthetic data only.
- No cloud or `gcloud` commands, billing changes or WhatsApp sends without explicit approval; show each cloud command first.
- Tests first. Run `ruff check`, `ruff format --check` and `pytest` (with the emulator) before every commit.
- Plain commit messages, no attribution lines. Open PRs with `gh`; the owner merges them.
- The owner starts the Firestore emulator (port 8081), uvicorn and cloudflared. Ask when needed.
- Gemini key is from a separate free-tier project. Never link billing to it.
- Reports after each stage: what changed, acceptance results, anything unverified. Short.

## Approved decisions (1 Dec 2026)
1. One additive contract PR from `origin/main`: `update_order` tool, optional `orders.replaces` / `orders.replaced_by`, an audible-start client event in `ws_protocol.md`.
2. Edit after confirm = undo, then re-enter now, with `replaces`/`replaced_by` written on re-entry. A single transaction comes after the deadline.
3. Add `SKU-ATTA-20` at Rs 820 (stock 100). "20 kilo ke bag" means 6 bags of 20 kg. Update `docs/SEED_DATA.md` and tests. The golden path (C-001, 25 bag atta + 10 case Parle-G = Rs 12,900, exposure 46,500 vs limit 40,000, T2 approval) stays untouched.
4. Separate small commits: typed "nahi" then "haan" wrong commit; client undo not scoped to the session; trace writes best-effort so they can never fail a commit.

## Stage plan
1. Contract PR, small fixes, new trace events (model first token, transcript final, audible start), concurrent `find_*`, trace off the hot path, explain 2 skipped tests, run Firestore suites on the emulator.
2. Redesign: server-side slate, `update_order`, `data.next`, one tool call per turn, remove phrase rules, preload catalog. Typed first, then voice. Acceptance: VC-001, VC-002 plus a regression test per bug.
3. WP-4.2: `request_approval` wired to WhatsApp; golden path end to end.
4. Cloud Run `asia-south1`, min-instances 1, Firestore Native, Secret Manager, runbook, Vertex Live test. Owner approves every cloud command.
5. Demo support: seed, scripted golden-path run, demo flow, measured latency. Tally mock + connector only if time remains.

Background: `docs/REVIEW_VOICE.md` (root causes, design, Tally design), `docs/voice_cases/` (VC-001, VC-002).

## Status
(updated below after each stage)

### Stage 1: done (1 Dec 2026), awaiting owner review

What is done
- PR #14 `contract-update-order` (https://github.com/meleo2125/vaaniflow/pull/14): `update_order` in `contracts/tools.json` with input/result models in `app/tool_models.py` (not yet in `IMPLEMENTED_TOOLS`, so the model cannot call it), `orders.replaces/replaced_by` in `firestore_schema.md`, client event `audio.started` in `ws_protocol.md`, DECISIONS D-65..D-68.
- PR #15 `fix-engine-small` (https://github.com/meleo2125/vaaniflow/pull/15), one commit each, tests first:
  typed read-back is spent on any non-yes turn; client undo frames only reach the session's own orders (`own_session_only`); trace writes best-effort (`best_effort`); queued `TraceWriter` (one worker, flushed on session end); `dispatch_batch` runs `find_*` calls concurrently.
- Voice branch `wp-3-1-voice-gateway` (merged both PR branches in; not pushed as a PR yet): voice undo scoped, voice lookups concurrent, per-turn trace events `transcript_final` (heard), `model_first_token` (speak, detail.first) and `audible_start` (speak; latency = client `last_voiced_ts` to `client_ts`), page sends `audio.started`.
- The 2 skipped tests were `test_text_gateway` emulator tests (emulator down). With the emulator up: 205 passed, 0 skipped.

Not done / unverified
- Trace events are covered by mocked tests only; nothing was run against live Gemini or a real mic.
- The `audio.started` timing uses `outputLatency` when the browser reports it; no loopback measurement was made.
- Catalog reads inside `find_*` still hit Firestore each call (stage 2 replaces them with the session snapshot).

Next: stage 2 (slate + `update_order`, typed first). See `docs/REVIEW_VOICE.md` sections 4-5 and `docs/voice_cases/`.

## Resume commands
```
cd /home/mukesh/projects/vaaniflow
git checkout wp-3-1-voice-gateway          # integration branch, has PR #14/#15 merged in
firebase emulators:start --only firestore  # owner starts it (port 8081)
cd services/api && uv run ruff check . && uv run ruff format --check . && uv run pytest -q
cd apps/web && npm test
```
After PR #14 and #15 merge to `main`: `git fetch && git merge origin/main` on the voice branch (the same commits, so the merge should be clean).
