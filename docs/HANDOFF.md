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

### Stage 1: in progress
