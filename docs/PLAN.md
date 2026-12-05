# PLAN: work ladder

Naming: **SP1-SP3** are spikes. **M/S/X numbers** (M1, S2, X1...) are PRD requirements.

Work is an **ordered ladder of levels**. Every level ends in something demoable. Never start the next level while the current one's acceptance test fails.

- **Idea deck due 3 Dec 2026, 11:59 PM IST.**
- **Prototype due 6 Dec 2026, 11:59 PM IST.** The exact checklist for the demo video, repo and deployed link arrives after shortlisting (D-56). Record the final demo after deploying to Google Cloud in WP-6.1.

Work packages (WP) are tagged with an owner: **A** voice + agent, **B** engine + integrations, **C** clients. Packages in the same level can run in parallel. Do the levels in order.

## Status table (update when a WP is done)
| WP | Title | Owner | Status | Notes |
|---|---|---|---|---|
| SP1 | Voice spike | A | done (caveats) | PR #1, `services/api/spikes/sp1`. Decisions D-18..D-29. Real-mic acceptance passed except interrupt 387 ms vs 300 ms target; Vertex untested; noise and language issues in D-28. |
| SP2 | WhatsApp spike | B | done (caveats) | Commit `c8f4ee4` and live follow-up. Real owner tap logged approval for AP-0010 (1,403 ms webhook age). Outside-window result remains untested. See D-30–D-35. |
| SP3 | Cloud + credits spike | C | partial | Mumbai echo, ten-minute hold, cold and warm starts, and Firestore measured. Gemini Live first audio measured locally and from Mumbai with a free-tier key. Phone-browser check unverified. Retest teardown verified (D-40–D-49). |
| WP-1.1 | Tool models, ERP connector and seed | B | done | Commit `011d1ca`. Pytest reset the Firestore emulator and read C-001 through the ERP connector with outstanding 33600. |
| WP-1.2 | Trace emitter and Firestore indexes | B | done | Commit `5aaf370`. An event written by `emit()` was visible in the Firestore Emulator UI. |
| WP-1.3 | Action pack loader | A | done | Commit `565ef67`. Unit tests loaded both packs and verified all 15 declared tools, plus policy and lexicon. |
| WP-1.4 | Web scaffold and live orders | C | done | Commit `3f4644d`. All three routes rendered in Firefox, and `/erp` showed 13 seeded orders without a reload. |
| WP-2.1 | Order engine and disambiguation | B | done | PR #12. U-01–U-20 passed. The emulator classified the ₹12,900 Sharma order as T2 at ₹46,500 projected exposure. |
| WP-2.2 | Transactional commit, idempotency and undo | B | done | PR #12. U-21–U-30 passed. Simultaneous confirmations created one order and one debit. Undo posted linked reversals, and the dispatch timestamp blocked undo. |
| WP-2.3 | Typed Gemini session and engine tools | A | done | Commit `fa78d8f`. Live prompt cases 1–4 and 6–7 passed. The browser corrected the T1 draft to six bags, confirmed A-1042 for ₹2,520, and Firestore showed one debit. |
| WP-3.1 | Voice gateway: browser audio over WebSocket to Gemini Live, tools through the engine | A | built; phone-tested on Cloud Run | Branch `wp-3-1-voice-gateway`. Phone tests on 1 Dec 2026 (Cloud Run revisions 00006 to 00008): Hinglish orders, read-back, separate yes, undo, owner-approval gate. Caveats: interrupt latency 387 ms vs the 300 ms target, noise and language limits (D-28); Tamil and Devanagari patterns have had no native-speaker review. |
| WP-5.2 (claim guard) | Completion-claim guard (D-51, D-74) | A | done | `engine/claims.py` plus typed and voice wiring. U-41 and P-9 pass in tests (no live voice run yet). Review fixes: stale voice correction, claim plus question in one sentence, "ko" and "successfully" phrasings. |
| WP-3.3/4.4/5.1 (web) | `/erp` DistroOS live, owner approvals, `/trace` timeline, `/rep` draft card | C | partly done | D-75. Checked in a browser against the emulator. Not done: ROI meter, slot flags, Cloud Firestore access. |
| WP-3.2 (mic UI) | `/rep` voice session: capture, playback, barge-in, hold-to-talk | C | built, not tried on a phone | D-76. Synthetic-microphone browser check only; no real microphone, no deployed run. |
| MCP tool server (D-83..D-86) | Pack tools over MCP; `ORDER_TOOL=mcp` gateways; voice undo offer | A/B | done on a phone (typed replay 13/13, phone test with order, retailer list, stock, two undos) | Branch `wp-mcp-tool-server`. In-process MCP only; the HTTP `/mcp` read endpoint for the Ops agent is not built. Not deployed. |
| WP-5.4 (S6) | Read-only ADK Ops agent | A | done locally and on Cloud Run (rev 00010) | D-88. `scripts/ops_check.py` on `gemini-2.5-flash` with emulator data: summary matched records, approve/cancel attempt changed nothing (10 checks passed, pending-approval naming not measured). Cloud Run run 2 Dec 2026 on `gemini-3.5-flash` (Vertex): same 10 checks passed, pending-approval naming still not measured. |

(Add one row per WP as you finish it, with the PR or commit.)

## L0: Spikes (de-risk before building). Run SP1, SP2, SP3 in parallel. Timebox each at 90 minutes of blocking.
**SP1 Voice spike (A).** Goal: prove a browser mic can talk to a Live model and call one tool.
- Do: minimal FastAPI WS + HTML page, stream mic PCM16 16 kHz, play 24 kHz audio, one dummy tool `find_customer`.
- Resolve and write into `DECISIONS.md`: (1) which model ID works for `LIVE_MODEL` (candidates, in this order: `gemini-3.1-flash-live-preview` (named as the recommended Live model in Google's `gemini-live-api-dev` skill), `gemini-3.8-live`, `gemini-live-2.5-flash-native-audio`; model names and deprecations change often, so list the models your key/project can actually see first; keep the one that does native audio, Hindi-English, barge-in, parallel tool calls), (2) ADK `run_live` vs raw `google-genai`, (3) AI Studio vs Vertex env switch works, (4) region, (5) measured first-audio latency, (6) session limit and whether resumption works.
- Acceptance: say "Sharma ji ke yahan atta" in Hindi-English, hear a spoken reply, see the tool call logged, interrupt mid-reply and the audio stops.
- Fallback: if ADK Live is unstable, use raw `google-genai` Live (D-04) and keep the same tool wrappers.
**SP2 WhatsApp spike (B).** Goal: owner receives a message with Approve/Reject buttons and the tap reaches our backend.
- Do: Meta developer app, test number, add your own number as recipient, send an interactive button message, webhook via cloudflared/ngrok, log the button reply. Steps in `SETUP.md`.
- Acceptance: tap Approve on a real phone, backend logs `{approval_id, decision}`.
- Fallback: use the `/erp` Approvals page to continue development. The submission demo requires a real WhatsApp tap (see `DEMO_SCRIPT.md`).
**SP3 Cloud spike (C).** Goal: the deploy path exists.
- Do: GCP project, enable APIs, Firestore (Native) + emulator, Secret Manager, deploy a hello FastAPI on Cloud Run with a WebSocket echo, check credit balance after the organisers' credits arrive.
- Acceptance: public `wss://` echo works from your phone browser.
- Fallback: run the API locally behind cloudflared for development while restoring Cloud Run deployment for the final demo.

## L1: Foundations (contracts to code)
- **WP-1.1 (B)** Pydantic models for every tool input/output from `contracts/tools.json`; Firestore connector with the `ErpConnector` interface; `scripts/seed.py` loads `SEED_DATA.md` exactly. Acceptance: `pytest` seeds the emulator and reads back customer C-001 with outstanding 33600.
- **WP-1.2 (B)** Trace emitter (`trace.py`) + Firestore indexes. Acceptance: `emit()` writes an event visible in the emulator UI.
- **WP-1.3 (A)** Pack loader: YAML to tool registry + policy + lexicon. Acceptance: unit test loads both packs and lists their tools.
- **WP-1.4 (C)** Web scaffold: Vite + React + TS, routes `/rep`, `/trace`, `/erp`, Firestore SDK configured, shared theme. Acceptance: three routes render, `/erp` Orders list shows seeded orders live.

## L2: Text-mode brain (no audio yet). Fastest way to find logic bugs.
- **WP-2.1 (B)** Engine core: `find_customer` (rapidfuzz + phonetic + route boost), `find_sku`, `drafts.py`, `validate.py`, `policy.py`, `confidence.py` per `POLICY_RULES.md`. Acceptance: all `TEST_PLAN.md` unit cases U-01..U-20 pass.
- **WP-2.2 (B)** `commit.py`, `undo.py`, idempotency. Acceptance: U-21..U-30 pass, double confirm writes once.
  - The dispatch writer that sets `orders/{order_id}.dispatched_at` is still to be built with the delivery work (X1).
- **WP-2.3 (A)** Voice agent's prompt and engine-backed tools driven by **typed text** (`text` event in WS) via the raw `google-genai` Live client (D-55). Acceptance: prompt tests 1-4 and 6-7 from `AGENT_PROMPT.md` pass on the live model with text input.
- Demoable: a typed conversation places an order; Firestore rows appear.

Follow-ups from the typed walkthrough:

- **Latency (WP-3.1 and WP-5.1).** In the live typed run, the span from the first tool call to the read-back result was 2,055 ms. The five engine calls totalled 475 ms, and direct confirmation took 252 ms in the engine. Measure from input to displayed or spoken reply, including model round trips and tool execution. Reduce avoidable tool rounds while preserving fresh stock and credit checks.
- **Natural phrasing (WP-3.1 and WP-5.3).** Gemini routed `nhi 6 bag` to the edit tool. Typed evidence now accepts that correction, and a direct `haa` or `haa kardo` can confirm the displayed version. Extend the test corpus with alternate word order, plurals, fillers such as “of,” and number words. The typed checker still needs clearer evidence for “5 bags of 10 kilo atta” and “five bags of 10 kilo atta.” Re-ask when item-to-quantity binding is unclear.

## L3: Voice on the golden path (the core demo)
- **WP-3.1 (A)** Gateway audio pump + barge-in + transcription events + `audio.flush`. Acceptance: speak the golden-path first sentence, hear a read-back, interrupt it with a correction, draft updates. Also: language lock in the prompt (Hindi, English, Tamil only), the junk-transcript rule and noise gate at the gateway (D-52: a junk turn makes tool wrappers return `INVALID_STATE` with `data.next`, plus a `junk_transcript` trace event). Acceptance adds: TEST_PLAN P-8 passes (Spanish or unrelated chatter gets "Awaaz clear nahi aayi, dobara bolna?" and no tool call).
  - Local acceptance uses `http://localhost:5173/voice-check.html` with the API, the seeded Firestore emulator and Vite running. Say “Sharma ji, paanch bag das kilo atta likh do,” interrupt the ₹2,100 read-back with “Nahi, chhe bag,” and expect `audio.flush` followed by a ₹2,520 read-back. Then say “haan” and check for one confirmed order. Repeat with Spanish or unrelated chatter while a draft is open and verify P-8. The preview reports speech end to first gateway audio, last voiced chunk to first browser audio, tool time and microphone onset to flush.
- **WP-3.2 (C)** `/rep` screen: AudioWorklet capture, playback queue with instant flush, transcript with language tag, draft card with confidence chips, noise meter, state indicator, Undo button. Acceptance: all `ws_protocol.md` server events rendered. Also: client-side local barge-in with server confirmation and 20 ms capture chunks (D-54): playback silenced locally within about 100 ms of speech onset, `audio.flush` confirms, resume if unconfirmed after 700 ms; `echoCancellation` and `noiseSuppression` on, headset recommended, adaptive noise floor as in the SP1 page; the red flag UI for `FALSE_COMPLETION_CLAIM` errors (D-51), shown on the draft card until the rep dismisses it. Acceptance adds: measured mic-onset-to-silence reported next to the server `audio.flush` time.
- **WP-3.3 (C)** `/erp` DistroOS live: Orders, Customers+ledger, Inventory with row flash. Acceptance: a committed order appears with flash and stock/ledger update without reload.
- Demoable: golden path **without** approval (use a smaller order that stays under the limit).

## L4: Human in the loop (what judges remember)
- **WP-4.1 (B)** Approvals engine: reserve stock, approval doc, resolve, expire; `POST /api/approvals/{id}/resolve`. Acceptance: U-31..U-40.
- **WP-4.2 (B)** WhatsApp connector: send interactive buttons, webhook verify + parse, retailer confirmation text in Hindi, undo cancellation text. Acceptance: real phone tap resolves the approval.
- **WP-4.3 (A)** Async event injection (`inject.py`) so the agent speaks proactively when approval arrives. Acceptance: with the rep silent, tapping Approve makes the agent speak within 3 s and read back.
- **WP-4.4 (C)** `/erp` Approvals tab with Approve/Reject buttons; `/rep` shows `approval.update` state.
- Demoable: the **full golden path** from `DEMO_SCRIPT.md`, including the real WhatsApp tap.

## L5: Glass box (differentiator) and trust
- **WP-5.1 (C)** `/trace`: live timeline, actor chips, per-step ms, human-gate highlight, first-audio latency chip, cost per order (ROI meter, S4).
- **WP-5.2 (A)** Read-back enforcement edge cases, confidence re-ask under noise (S2), undo by voice (S1), duplicate guard conversation (S7). Also: the completion-claim guard (PRD M9, D-51): `engine/claims.py` detector, per-turn `confirm_order` tracking, `claim_blocked` trace event, `FALSE_COMPLETION_CLAIM` WS error, correction injection. Acceptance: U-41 and P-9 pass, false completion claims reaching the rep unflagged = 0 on the voice test set.
- **WP-5.3 (B)** Replay harness `scripts/replay.py` + `noise_mix.py` + voice test set, metrics script that prints the five success metrics (PRD section 7).
- **WP-5.4 (A, S6)** Committed minimal read-only ADK text Ops agent. Use only the engine's existing read tools (`get_order`, `credit_exposure`, `list_pending_approvals`) for a daily summary of selected orders, outstanding credit for selected customers and pending approvals. Model proposes, engine disposes. **Acceptance:** the summary matches the synthetic records and an attempted approval or order change leaves them unchanged. Repeat these checks on Google Cloud in WP-6.1 to complete S6. **Fallback:** if it cannot be built in time, change the idea deck wording before 6 Dec 2026.
- Demoable: rehearse the golden path with the trace on screen and check the Ops summary against the seeded data.

## L6: Polish and ship
- **WP-6.1 (C)** Cloud Run deploy, including S6, with env-driven settings and Secret Manager. Complete `.env.example` and `make deploy`. Test the public URL on a phone over mobile data and record the demo with the URL visible and a real WhatsApp approval tap. Register S6 in Gemini Enterprise when the post-shortlist access supports it (OQ-3).
- **WP-6.2 (A)** Failure behaviour: session drop/reconnect, WhatsApp down fallback line, Tamil/Hindi greeting variants.
- **WP-6.3 (B)** Run the Cloudflare `security-audit` skill on this repo (see CLAUDE_CODE_SETUP.md section 7), fix findings that matter, note the rest in the README. README with run instructions, architecture diagram image, test results table (numbers from the metrics script).
- **WP-6.4 (all)** Verify the submission pack against the organisers' post-shortlist checklist (D-56).

## L7: Stretch (only after L6 passes; cut first, in this order from the top)
1. **X1 Delivery & COD pack hot-swap** (A+C): same gateway, `pack=delivery_cod`, `/rep` title and labels change from pack UI config. Tools in `contracts/tools.json#/packs/delivery_cod`. Acceptance: record one delivery + cash collection by voice.
2. **S5 Voice summary to owner** (B): TTS + ffmpeg to OGG/Opus, send as WhatsApp audio.
3. **X3 Part-approve** (B), **X2 Second language** (A), **X5 real Tally adapter** (B), **X4 Offline queue** (C).

## Dependencies at a glance
```
SP1,SP2,SP3 -> L1 -> L2 -> L3 -> L4 -> L5 -> L6 -> L7
                     WP-2.3 needs SP1 | WP-4.2 needs SP2 | WP-6.1 needs SP3
```

## Risks and fallbacks
| Risk | Signal | Fallback |
|---|---|---|
| Live model ID / region confusion | SP1 fails with model-not-found | Use whichever Live model answers; env var only; note in DECISIONS |
| Live session drops | dropped streams, no tool calls | Reconnect the raw `google-genai` Live session with resumption (D-26) |
| Hinglish numbers misheard | wrong qty in tests | Confidence re-ask (S2), read-back always, digit-by-digit spelling |
| WhatsApp setup blocked | no recipient, permission or account subscription | Continue development via `/erp` Approvals and restore real phone taps before recording (D-30–D-35) |
| Credits not available | billing errors | AI Studio key for dev; ask organisers; keep cost low (short sessions, 10 min cap) |
| Session cap (about 10 min) | disconnect mid-demo | Keep sessions short; resumption; re-inject draft on reconnect |
| Demo data dirty after a take | duplicate guard fires | `POST /api/seed/reset` before every take |
| Noisy room during recording | bad transcripts | Record in a quiet room with a headset, show the noisy test in the replay metrics instead |

## Rules of the ladder
1. Do not start level N+1 until level N's acceptance passes on the golden path.
2. If a WP takes more than 90 minutes blocked, use its fallback and write the decision in `DECISIONS.md`.
3. Update the status table in the same commit as the work.
4. Recording the video takes priority over any L7 item.
