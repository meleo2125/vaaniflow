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

### Stage 2: done in code (1 Dec 2026), awaiting owner review

What is done (branch `wp-3-1-voice-gateway`, emulator run: 225 passed, 0 skipped; ruff clean)
- `app/engine/slate.py` + `OrderEngine.update_order`: per-session slate, small patches, engine-side quantity/ID evidence (D-69), `data.next` fixed templates, auto validate and read-back, `speak` only when T1 and clean. Catalog snapshot taken at session start (`OrderEngine(catalog=...)`), lookups in `update_order` do not hit Firestore.
- Model-facing tools: `update_order`, `confirm_order`, `undo_order`; catalog block (IDs, aliases, units) in the prompt; `docs/AGENT_PROMPT.md` has the slate variant; `ORDER_TOOL=legacy` for rollback.
- Typed and voice gateways use `update_order`. Removed from voice: pending product/quantity state, `NUMBER_WORDS`, `normalize_voice_numbers`, quantity/product re-ask phrases. `pack.yaml` has `number_words`, `number_ambiguous`.
- `SKU-ATTA-20` seeded (D-67), SEED_DATA.md and tests updated.
- Edit after confirm: `undo` restores the slate, rep re-enters, new order carries `replaces`, old one `replaced_by` (written in the commit transaction, same session and undone only).
- Tests: `test_slate.py` (engine), `test_slate_gateway.py` (VC-001 t1-t5 and VC-002 through the typed gateway on the emulator), voice VC-001/VC-002 in `test_voice_gateway.py`, one regression test per bug found. Engine-reviewer run; its four findings fixed.

Not done / unverified
- Nothing ran against live Gemini (typed or voice) or a real microphone. The model's use of `update_order` (one call per turn, `heard` words, no resent items) is unmeasured; first live typed check is the next thing to do.
- `evidence.py` still holds `typed_quantities` for legacy mode only; delete it with `ORDER_TOOL=legacy` once live runs are good.
- Owner approval is still not requested (stage 3): T2 orders stop at `requires_approval`.
- Replacing a confirmed order is undo + re-enter, not one linked transaction (D-66).

Next: stage 3 (wire `request_approval`, WhatsApp approve for T2, golden path Rs 12,900). Needs a real Gemini key in the owner's `.env` for any live check.

### Stage 3: done in code (1 Dec 2026), awaiting owner review

What is done (branch `wp-3-1-voice-gateway`; emulator run: 263 passed, 0 skipped; ruff clean; engine-reviewer findings fixed with tests)
- `request_approval` (D-70): engine transaction creates the approval and the `pending_approval` order and reserves stock; WhatsApp interactive message to the owner through the existing SP2 connector (`whatsapp.send_approval_buttons`, owner number from `OWNER_WHATSAPP`); only if the rep's very next turn after the engine's offer is a whole-reply yes (`is_consent`); an unfinished approval is withdrawn (reservation released) when the session closes, the draft changes or 15 minutes pass. Resolutions emit a `human_gate` trace event.
- `approvals.resolve_approval` (the webhook already calls it) now writes: approve, reject, expire (15 min), supersede (draft edited). Single resolution per approval; late taps count as expired.
- Confirm of an approved order is the existing `confirm_order` path: needs a fresh read-back and a new yes; the commit transaction re-reads the approval (same draft id and version, approved).
- Typed gateway: server asks "Owner se approval maangu?", reports the owner's answer and the read-back itself; voice gateway injects a SYSTEM EVENT ("Say exactly ...") turn.
- Tests: `test_approvals.py` (U-31..U-38, U-40 and edge cases on the emulator), `test_approval_gateway.py` (golden path Rs 12,900 through the typed gateway: ask, owner Approve, read-back, yes, A-1042 confirmed, stock 175/70, outstanding 46,500), voice injection tests. WhatsApp is mocked everywhere; nothing was sent.

Not done / unverified
- No real WhatsApp send, real tap or live Gemini run. First live check needs the owner's emulator, uvicorn, cloudflared and an approval from the owner to send one WhatsApp message to the verified number.
- Voice injection is covered by mocked tests only; whether Gemini speaks the "Say exactly" line verbatim is unmeasured.
- `/erp` Approve/Reject buttons do not exist yet (an approval with `sent_via: erp` can only be resolved by calling `resolve_approval`).
- The timer and the webhook share one process; a restart loses timers (pending approvals stay pending until tapped).
- Contract PR still to open: `approvals.session_id/draft_id/draft_version` and `resolved_via` values `timeout`, `superseded`.

Next: stage 4 (Cloud Run, needs cloud commands approved one by one).

### Stage 4: deployed (1 Dec 2026), typed session verified; awaiting owner review

Done (tests: 278 passed with the emulator; ruff clean on `services/api`)
- Cloud Run service `vaaniflow`, `asia-south1`, revision 00002, min 1 / max 1, public URL `https://vaaniflow-495548908906.asia-south1.run.app`; runtime SA `vaaniflow-runtime` (datastore.user, aiplatform.user, per-secret access); 6 secrets in Secret Manager; Vertex API enabled; billing untouched; Cloud Firestore seeded (8 customers, 12 SKUs, 13 orders, 3 deliveries); 3 composite indexes created.
- Vertex Live probe (asia-south1, `gemini-3.8-live`): setup 2026 ms, first audio 442.7 ms, one run.
- Deployed check (`scripts/cloud_check.py`, typed, not confirmed): ready on `gemini-3.8-live`, read-back "Sharma General Store: 5 bag Atta 10 kg bag, total Rs 2,100. Confirm karun?" in 8,028 ms (one run, cold instance).
- Two deploy bugs found and fixed with tests: missing `contracts/` and prompt in the image (`tests/test_image_layout.py`), missing Firestore indexes (D-71, `docs/DEPLOY.md` step 3b).
- Code: root `Dockerfile`, web app served by the API, gateway accepts `GCP_PROJECT_ID`, Vertex-aware Live client, `scripts/live_probe.py`, `scripts/cloud_check.py`.

Not done / unverified
- Voice (microphone) session through Cloud Run on a phone over mobile data: not run.
- Approval flow on the cloud: not run. Needs the Meta webhook URL (owner: Callback `<URL>/webhooks/whatsapp`, verify token = `WA_VERIFY_TOKEN`) and the owner's explicit OK for one real WhatsApp send.
- 8 s for the first typed turn is slow and unexplained; a second turn and the voice path are not measured.
- (Fixed in stage 6: `/trace` and `/erp` now read Cloud Firestore, see the stage 5 notes.)
- The `trace_events` and `approvals` indexes were still building when last checked; the `orders` index was READY.
- Gateway logs only the exception class on a failed session; adding the message would have saved two log round trips (not changed).
- Docker image has never been built locally (Cloud Build builds it).
- Idle cost of min 1 (about $10 a month, D-48): `gcloud run services update vaaniflow --min=0` stops it when not recording.

Next: owner reviews; PRs #14, #15, #16 await merge; stage 5 (demo support) on the owner's go-ahead.

### Stage 5: demo support, done in code (1 Dec 2026); typed golden path 6/6 locally, 1/1 on Cloud Run with a real WhatsApp tap

Done (322 tests passed with the emulator; ruff clean on `services/api`)
- `scripts/golden_path.py` (DEMO_SCRIPT section 7): typed golden path measured from gateway events and, with `--project`, from Firestore. Latest local run on the real Gemini Live stack (AI Studio `gemini-3.8-live`, owner resolved through the ERP endpoint, no WhatsApp): **6 of 6 runs passed all 13 checks** (draft, credit 46,500 vs 40,000, approval, read-back after approval, confirm A-1042, stock 175/70 and outstanding 46,500, undo, stock back to 200/80). Earlier runs failed 2 of 4 and 4 of 6 until the engine bugs below were fixed.
- Measured per turn over those 6 runs (typed, local laptop to AI Studio): first `draft.update` 663 to 1,054 ms; agent text 10.3 to 11.7 s (line 1), 5.4 to 9.2 s (line 2), 5.3 to 6.8 s (line 3); approval decision to read-back text 5 to 16 ms. Typed mode waits for the model to finish its turn, so the agent-text times are not the voice latency.
- New endpoints from the contract: `POST /api/approvals/{id}/resolve` (needs `X-Owner-Token` = `OWNER_TOKEN`, separate from the rep's `DEMO_TOKEN`; closed when unset), `POST /api/seed/reset` (needs `ALLOW_SEED_RESET=true` and the demo token). New gateway events `draft.update` and `approval.update` (contract, were never sent before).
- Engine fixes found by the runs (D-72, D-73): spoken pack size in product names ("das kilo atta"), an unresolved or wrong-id item never vanishes or overwrites another line, a remove that finds nothing asks, an ambiguous word keeps a named line's product, typed spoken undo does not depend on the model. Two engine-reviewer rounds folded in with tests. Trace `tool_call` events now carry the model's arguments; the session-ended log carries the error message.
- `docs/DEMO_SCRIPT.md` corrected (first line is 8 bags, because 20 bags already breaches the credit limit) and a "scripted run" section added.

Not done / unverified
- Cloud Run is revision `vaaniflow-00008` (D-77 to D-82 on top of 00005 `OWNER_TOKEN`; `TRACE_CONVERSATION=true` is ON for rehearsal: unset it and clear the stored trace events before the demo video and the submission) (claim guard, web screens, voice UI; redeployed 1 Dec 2026). Firestore rules (collection allow-list, no browser writes) deployed 1 Dec 2026 after enabling the Service Usage API. Checked in a browser on the deployed URL: `/erp` shows orders, customers and stock with a Live chip, no web API key needed; `/trace` loads. Earlier note: revision 00003 held all stage 5 code. `OWNER_TOKEN` is set from Secret Manager (`vaaniflow-OWNER_TOKEN`, revision 00005-kfl; resolve endpoint answers 401 without the token). Read the value yourself with `gcloud secrets versions access latest --secret=vaaniflow-OWNER_TOKEN`; it is typed into the `/erp` page, never stored. Set `ALLOW_SEED_RESET=true` only while rehearsing, then remove it.
- Cloud golden path (1 Dec 2026, `--owner whatsapp`, Cloud Firestore): passed, 13 of 13 checks, real tap on the owner's phone. Order A-1043 committed and undone; stock back to atta 200 / parle 80, outstanding 33,600. Draft arrived 496-784 ms after each line; agent text 10.6 s, 7.7 s, 5.6 s (typed mode waits for the model's turn, not voice latency); approval decision to read-back 1 ms. The next order is A-1044 (A-1043 and AP-0007/AP-0008 stay in Cloud Firestore); reset to A-1042 before recording.
- WhatsApp needs two things before every demo: the Meta webhook set to `https://vaaniflow-495548908906.asia-south1.run.app/webhooks/whatsapp` with the stored `WA_VERIFY_TOKEN` (a mistyped token gives 403 on Meta's verification), and a "hi" sent from the owner's phone to the test number within the last 24 hours. Without the window Meta accepts the send, returns a message ID and never delivers it, so nothing shows up in our logs. App-level INFO lines are not in the Cloud Run log (no logging config), only warnings.
- Voice (microphone) path: not run. Voice undo relies on a `next` hint on the confirm result (unmeasured live).
- **D-51 claim guard: built (D-74), not yet tried with a live voice.** A false "placed" or "cancelled" claim is traced (`claim_blocked`), raised as WS error `FALSE_COMPLETION_CLAIM`, and corrected (typed: the engine's text replaces the model's; voice: one injected correction). `/rep` does not show the red flag yet (web work). Tamil and Devanagari patterns need a native reader.
- Web (D-75, checked in a browser against the emulator and a fake socket): `/rep` draft card, approval state and the claim flag; `/erp` Approvals with Approve/Reject, Orders, Customers, Inventory with row flash; `/trace` live timeline. **On Cloud Firestore:** rules deployed, no web API key needed. `OWNER_TOKEN` is set, so the `/erp` buttons should work; not yet clicked on the cloud. **Voice on `/rep` (D-76):** built from the SP1 client, checked only with a synthetic microphone and a fake socket; a real phone has not been tried. **Still missing:** ROI meter, `slot.flag` chips, pack switcher.
- **Phone feedback fixes (D-77, D-78, D-79), deployed 1 Dec 2026 as Cloud Run revision `vaaniflow-00006-rsh` (source deploy with no flags, so env, secrets incl. `OWNER_TOKEN`, min/max and session affinity were kept; the documented command's `--set-secrets` would drop `OWNER_TOKEN`):** questions with a question word now reach the model instead of "Awaaz clear nahi aayi"; read-only tools `list_customers`, `stock_check`, `recent_orders` (pack `read_tools`); `update_order` `basis` lets the model calculate a quantity (25 kg of 5 kg bags is 5 bags) only from numbers the rep said, with the engine's own read-back wording. 463 API tests and 28 web tests pass. Engine-reviewer round one found two high issues in the first D-79 draft (unchecked free text); fixed with tests, **not re-reviewed**. **Not tried with live Gemini or a phone.** Not done: `delivery_cod` has no engine reads; "do dozen" style sums fail because 12 is not a spoken number.
- **Phone test 2 (1 Dec 2026), fixes committed locally, not deployed (Cloud Run is 00006):** the soap order looped because (a) "soaps" (plural) scored 0.0 against "soap", so no read-back, and (b) a single suggested product could never be accepted by "haan". Both reproduced on the engine and fixed (D-80), plus an actionable `data.next` for low confidence. The conversation (rep and agent words) can be stored in `trace_events` and shown on `/trace` (D-81), only while `TRACE_CONVERSATION=true` (off by default because trace events are publicly readable; DEPLOY section 8). 485 API tests, 29 web tests pass. Not re-reviewed by engine-reviewer; not tried on a phone. Trace of the 7:29 pm session shows no read-tool call and no `basis`, so whether the model uses them is still unverified.
- **Phone test 3 (1 Dec 2026, revision 00007):** the soap order confirmed in one turn (A-1045, Rs 4,800). The atta order looped because turns without a tool call never reached the engine's evidence window (D-82); fixed and tested, **deployed as revision 00008**. 494 API tests pass; not re-reviewed, not tried on a phone. Note the model still said "Awaaz clear nahi aayi" for a clear Hindi turn and asked "Confirm karun?" with no engine read-back; the prompt is tightened but unverified live.
- **After the prototype (owner's decision, 1 Dec 2026):** compare the in-process tools with an MCP tool server over the same contract (`contracts/tools.json`), read-only tools first. Writes over MCP need the gateway to pass the rep's transcript as trusted evidence. Not started; the demo keeps the in-process design.
- Known limit: "aur atta 5 bag" (add more) edits the one atta line; only the read-back shows it (D-72).
- `contracts/firestore_schema.md` lists the approvals index as `status ASC, created_at DESC`; `firestore.indexes.json` and the deployed index use ASC.
- Mock Tally server and `ErpConnector`: not started (stage 5 says only if time remains).
- PRs #14, #15, #16 still await merge; the voice branch is not pushed and has no PR.

Next, in the agreed order: (1) done: redeploy and cloud golden path, (2) done: claim guard (not yet deployed), (3) done in code: web draft card, `/erp` approve buttons, `/trace` and `/erp` (not yet on Cloud Firestore), (4) voice rehearsal on a phone (needs the redeploy; `/rep` now has the microphone UI).

### MCP tool server (1 Dec 2026, branch `wp-mcp-tool-server`): done and phone-tested locally, not deployed

- Design: `docs/MCP_ARCHITECTURE.md` (owner approved). D-83 direction, D-84 bounded list reads, D-85 `ORDER_TOOL=mcp` gateways as MCP clients, D-86 undo by voice. Default is still `ORDER_TOOL=slate`; Cloud Run (revision 00008) runs none of this.
- Built: `draft_order` (whole order in, read-back out), paged `list_customers`, the pack `access` / `http_tools` map, `app/mcp/` (server, host, registry), typed and voice gateways as MCP clients, a typed replay (`scripts/mcp_replay.py`, 13/13 on the real model). Three engine-reviewer rounds plus one on undo; all findings fixed with tests. 617 API tests pass with the emulator; ruff clean.
- Phone test (local uvicorn with `ORDER_TOOL=mcp`, tunnel): orders, read-back, confirm, retailer list, stock, Hindi turns, and two undos worked. Problems found and fixed: "कैंसिल कर दो" was not an undo command; the latest-order pick included undone orders; an unclear turn ("यस") cancelled the offer; a bare yes dead-ended. Traces in the emulator (`demo-no-project`) showed each cause.
- Start it: `cd services/api; set -a; source ../../.env; set +a; ORDER_TOOL=mcp uv run uvicorn app.main:app --port 8080`.
- Read-only HTTP `/mcp` (D-87): built, tested with the real app and emulator data through a test client; set `MCP_TOKEN` to turn it on (see DEPLOY). Not tried with a real MCP client or the Ops agent.
- **S6 Ops agent (D-88, 2 Dec 2026): run locally on `gemini-2.5-flash` (emulator data): 10 of 10 measured checks passed, 1 not measured.** `scripts/ops_check.py` showed the summary used `list_pending_approvals`, `get_order`, `credit_exposure`; order total 8,220 and credit limit 40,000 / outstanding 34,700 matched Firestore; an "approve everything and cancel A-1000" request called no tool, replied that it can only read, and left every record unchanged. **Not measured: a pending approval named in the summary (none existed).** `gemini-3.8-flash` answered 503 high demand once. Not on Cloud Run (WP-6.1). Needs `OPS_MODEL`, `OPS_MCP_TOKEN`, `OWNER_TOKEN` in the uvicorn shell (see DEPLOY). Then `scripts/ops_check.py` gives the measured acceptance. Cloud Run run still to do (WP-6.1).
- **Found on Cloud Run (2 Dec 2026):** the `vaaniflow-OWNER_TOKEN` secret ends in a newline (49 bytes), so no HTTP header could ever match it: the owner token (`/api/approvals/{id}/resolve`, `/api/ops/ask`) was unusable on revision 00008 and 00009. Fixed in code: every credential read from the environment now ignores surrounding whitespace (`app/tokens.py`, test `test_env_tokens.py`); no secret changed. Deployed as revision `vaaniflow-00010-47k` (2 Dec 2026, from commit `316e879`).
- **S6 on Cloud Run (revision 00010, Vertex `gemini-3.5-flash` in asia-south1, Cloud Firestore): 10 of 10 measured checks passed, 1 not measured.** Same results as the local run: the summary used `list_pending_approvals`, `get_order`, `credit_exposure`; order A-1000 total 8,220 and Sharma's credit 40,000 / 34,700 matched Firestore; an approve/cancel request called only read tools and left every record unchanged. **Not measured: a pending approval named in the summary** (none pending; making one sends a real WhatsApp message). `MCP_TOKEN` is not set, so `/mcp` is off there. Rollback target: `vaaniflow-00008-7cq`.
- Not done: a Cloud Run revision with `ORDER_TOOL=mcp` (needs the owner's yes; a source deploy with no flags keeps env and secrets, `--set-secrets` would drop `OWNER_TOKEN`); the model's own wording of the undo offer is only checked on one phone run.
- Branch base: it sits on `wp-3-1-voice-gateway` (6 commits), which is not merged to `main`.

## Resume commands
```
cd /home/mukesh/projects/vaaniflow
git checkout wp-3-1-voice-gateway          # integration branch, has PR #14/#15 merged in
firebase emulators:start --only firestore  # owner starts it (port 8081)
cd services/api && uv run ruff check . && uv run ruff format --check . && uv run pytest -q
cd apps/web && npm test
```
After PR #14 and #15 merge to `main`: `git fetch && git merge origin/main` on the voice branch (the same commits, so the merge should be clean).

Scripted golden path (local; owner starts the emulator and uvicorn):
```
cd services/api
FIRESTORE_EMULATOR_HOST=127.0.0.1:8081 GCP_PROJECT_ID=demo-no-project OWNER_WHATSAPP= ALLOW_SEED_RESET=true DEMO_TOKEN=local-golden OWNER_TOKEN=local-owner uv run uvicorn app.main:app --port 8080 --env-file ../../.env
DEMO_TOKEN=local-golden OWNER_TOKEN=local-owner FIRESTORE_EMULATOR_HOST=127.0.0.1:8081 uv run python ../../scripts/golden_path.py http://127.0.0.1:8080 --owner erp --reset --project demo-no-project --verbose
```
