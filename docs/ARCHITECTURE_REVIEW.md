# Architecture and backend review (6 Dec 2026)

Four read-only reviews (voice/agent, engine safety, backend reliability and security, data and matching),
merged and de-duplicated. Findings are by inspection and probes by the reviewers unless marked
**verified**. Nothing here has been changed yet. Effort is in hours; "today" means before the demo is
recorded, with the deadline at 11:59 PM IST on 6 Dec 2026.

## Verdict

- The core is sound: all business writes go through the engine, stock, credit and order numbers are
  allocated inside transactions, commits are idempotent, approvals and undo serialise correctly, the
  WhatsApp webhook is signed, and secrets are in Secret Manager. No big rewrite is needed before the deadline.
- The weak points are at the edges: **a public visitor can undo someone else's order**, a **Firestore
  error during confirm ends the session with an unknown outcome**, **idle sockets can lock judges out**,
  and the **keyword matcher decides things the model could settle**.

## A. Engine and safety (fix before judges open the URL)

| # | Finding | Effort | Today? |
|---|---|---|---|
| A1 | **Undo of another session's confirmed order (verified).** `session_id` is any UUID the client sends (`gateway.py:489`), and undo only checks it equals the order's stored `session_id` (`undo.py:77`), which anyone can read from `orders` or `trace_events`. Fix: refuse a `session_id` that is already active or already has orders or trace events. | 1.5 | yes |
| A2 | **Idle sockets hold all public slots.** The slot is counted at `gateway.py:509`, but the 10-minute limit starts only after the `start` frame (`:519` has no timeout, `:578`). Three silent sockets block everyone. Fix: 10 to 15 s timeout on `start`, enter `time_limit` first, one concurrent session per address. | 0.5 | yes |
| A3 | **Firestore error inside `confirm_order` ends the session, outcome unknown.** No try/except in `commit.py:27-75` or `_traced`; the idempotency key includes a per-connection `draft_id`, so a retry after reconnect is not recognised. Fix: catch, trace an error event, return `INTERNAL_ERROR` with "do not claim placed or failed". | 2 | yes |
| A4 | **Tool exceptions in general** (`voice.py:407-418`, `tools.py:34-83`) kill the voice session. Same fix as A3 for all tools. | 1 | yes |
| A5 | **Duplicate WhatsApp delivery** double-announces (message id is added after resolving, `whatsapp.py:236`). Money is safe (idempotent). | 1 | yes |
| A6 | `dispatch` has no allowlist: a model call to `credit_exposure` etc. runs even if the session did not declare it (`tools.py:36-80`). D-78 only stops the model volunteering credit. Fix: `if name not in model_tools(pack)`. Also state in docs that credit figures are readable in Firestore (rules). | 1 | yes |
| A7 | Approved-but-unbooked approval is not re-armed after a restart (`approval_bridge.py:63-88`), so stock stays reserved. | 1 | small |
| A8 | Approval spam: no cap per session or in total, so a public caller can flood the owner's WhatsApp and reserve stock. Cap about 3 pending. | 1.5 | after judging |
| A9 | Claim guard gaps: `draft_order` missing from `_EDITS` (`claims.py:106`); "A-1050 ho gaya" and "ऑर्डर बुक हो गया" are not detected. | 0.5 + 1 | `_EDITS` yes |
| A10 | Tests missing for: concurrency (double confirm, approve racing undo, double tap), spoofed session, Firestore faults, idle sockets, webhook duplicates. | 4 | after A1 to A5 |

## B. Operations before judges open the URL

1. `gcloud run services update vaaniflow --no-cpu-throttling` (approval expiry timers are `call_later`
   and do not run while CPU is throttled). New revision; do it right after recording.
2. Decide `DEMO_OWNER_APPROVAL`. It is **unset**, so the owner gate is real, and a judge's approval waits
   for the owner's phone. Setting it lets anyone approve any `AP-xxxx`. Keep it off unless the owner
   cannot be on the phone, and turn it off afterwards.
3. `PUBLIC_SESSION_SECONDS=480` (Live connections end at about 10 minutes; resumption is not implemented).
4. Confirm `TRACE_CONVERSATION`, `LOG_CONVERSATION` and `ALLOW_SEED_RESET` are unset (they were at review time).
5. Reseed before recording and before judging (removes test order A-1042 and stuck reservations;
   needs `ALLOW_SEED_RESET` temporarily). Shared state: a second judge repeating the script within 30
   minutes triggers P-DUP and needs approval, and stock drains.
6. Check `/erp` for stuck pending approvals; send "hi" from the owner number to open the 24 h WhatsApp window.
7. Rotate `PUBLIC_SESSION_TOKEN` after judging; `--min=0` if you want to stop idle cost.
8. Firestore rules allow anonymous unbounded reads of nine collections; `/docs` and `/openapi.json`
   are open. Low priority for synthetic data; add a billing budget alert.

## C. Matching and the model's role (the question the owner asked)

- The design the owner wants (simple tools, the model picks the product from the catalog, the engine
  verifies) **already exists as `ORDER_TOOL=mcp`** (`drafts.py:416-470`: ids from the ERP, transcript check
  advisory). Production runs `slate`, where the matcher can veto the model. Tonight's D-96, D-98 and D-99
  are patches for that one failure class.
- Switching production to MCP: 1 h to flip plus 2 to 3 h of phone rehearsal. **Risk medium:** it has had
  local phone tests and typed replay only, and `DATA_TOOLS` (`query_data`, `describe_data`) is ignored on it
  (D-94). Safe only as a Cloud Run revision with `--no-traffic --tag mcp`, rehearsed, then traffic shifted.
  **Recommendation:** not before recording; do it after the deadline, or tonight only with the owner's yes
  and a full rehearsal.
- **A defect in D-99 (mine):** unknown words are set aside, so "chana dal", "soya oil" and "fortune oil"
  fall back to the toor dal and sunflower oil, and a model id for them is accepted silently. Fix: a pack
  list `skus.variants` (chana, moong, urad, soya, mustard, groundnut, cooking) that makes the query
  "not found". 0.5 h. **Fix before deploying D-99.**
- **Data gaps cause most failures** (1.5 h, needs a cloud reseed):
  - SKU aliases: maggi, Maggie, मैगी, Parley, arhar, tuvar, tur dal, sunflower oil, Tamil words for every
    product (Tamil needs a native reader).
  - Number words: pachees, chaalis, saath, sattar, dozen; Tamil script and Tanglish numbers. Today they
    become `unbound_qty` and the agent re-asks.
  - Retailer honorifics: "Patel bhai", "Khan saab", "Joshi sahab" ask instead of resolving (the stripped
    pass never runs after a fuzzy hit); Murukan and Muruga for C-006.
- The prompt lists only route retailers although there are 8 (`gateway.py:557`); list all with a `route` flag.
- Read-back must match the engine text token for token (`voice.py:442-453`, "Rs" vs "rupaye") and any
  barge-in clears it (`:498-503`). Check traces for `READBACK_REQUIRED` before changing.
- Tool calls wait for the final ASR transcript, up to 3 s (`voice.py:380`, `:586-618`). Measure first.
- Session resumption and context compression are not configured (`live.py:102-139`). Public sessions are
  capped at 10 minutes, so no demo impact; team sessions will drop.

## D. Later and major (post-hackathon)

1. Production on the MCP path, model-first, with the matcher as a helper. 
2. Structured SKU attributes (brand, base, size value and unit, pack count, forms in hi/ta/en) generated at
   seed time; contract change in `firestore_schema.md`. 8 h, high risk.
3. Retrieval shortlist the model chooses from; the engine verifies the id is in the shortlist and the
   heard words are in the transcript. 12 h or more.
4. A labelled utterance corpus (about 100 phrases first, later ASR-noise variants and real transcripts)
   scored in pytest and CI with a gate of zero wrong commits. `seed/voice_test_set.json`, `replay.py`,
   `metrics.py` and `noise_mix.py` are stubs today; there is no CI (`.github` absent).
5. Persist draft, read-back and confirm state in Firestore (server-side state machine); then a separate
   approval service. Shared limits (Redis or Firestore) only matter beyond one instance.
6. Make the second pack real: `slate.py` reads pack number lexicons directly, and units are hard-coded
   in `matching.py` (against "values come from the pack").

Not worth doing: event-sourcing the ledger (ledger, movements and reversals already give an audit
trail), declarative policy (thresholds already come from pack YAML), ephemeral tokens for the browser
(would take tool execution out of the server and break the one rule).

## E. Already good, leave alone

Engine-only writes; idempotent commits and the transaction that re-reads customer, SKU and counter;
the T2 gate; approval, timeout, reject and undo serialised in transactions; engine-written read-back plus
a separate direct yes; fixed `data.next` templates; best-effort trace writes; bounded reads and the
restricted-field registry; webhook signature and owner-only sender; constant-time token checks; public
session limits keyed on the last `X-Forwarded-For` entry; secrets from Secret Manager; no conversation
text stored while the two logging flags are unset.
