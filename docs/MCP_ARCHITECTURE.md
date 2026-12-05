# MCP architecture: the voice model with a tool server

Status: **proposal for the owner's review (1 Dec 2026). No code written for it yet.** Branch `wp-mcp-tool-server`.
Read first: `docs/ARCHITECTURE.md`, `docs/POLICY_RULES.md`, `docs/REVIEW_VOICE.md`, D-52, D-58, D-65, D-69, D-72, D-79, D-82.

## 1. Why change

The phone tests (1 Dec) showed one failure mode three times: the engine blocked or re-asked for something the model had
understood correctly. Evidence from the traces:

| Session | What the model did right | What blocked it |
|---|---|---|
| 7:29 pm | Chose "Bath soap" for "5 cases of soaps" | Plural "soaps" scored 0.0 against "soap": no read-back, "haan" did nothing (D-80) |
| 8:23 pm | Worked out 25 kg / 5 kg = 5 bags | The earlier turns had no tool call, so the engine had never seen those words (D-82) |
| 8:52 pm | Resolved Atta 5 kg bag, draft valid (T1) | Transcript said "आटे" (inflected), catalog says "आटा": 0.0 again. The draft card showed 5 x 5 kg while the agent kept asking kg and bags |

Cause: the engine compares the **speech-to-text transcript** (a lossy second model) with what the **voice model** (which heard
the audio itself) chose, and lets the transcript veto. Every fix so far widened the matching (plurals, windows, scripts).
The design below removes the veto and moves safety to places that cannot be fooled by ASR spelling.

The model never writes to a system of record. That does not change.

## 2. Target shape

```
 Rep (browser /rep, 16 kHz PCM)                                   Owner (WhatsApp, /erp)
        |                                                                  ^
        v                                                                  |
 +-------------- Gateway (FastAPI, /ws/rep) ----------------+      approvals (engine)
 | audio pump, barge-in, VAD, junk gate (noise only)         |
 | TRUSTED CONTEXT (never sent to the model):                |
 |   final transcript per turn, "readback shown for v",      |
 |   "rep said a direct yes after it", claim ledger          |
 | MCP CLIENT  --- list_tools / call_tool --->               |
 +---------------------------|-------------------------------+
        ^  Gemini Live        |  in-memory MCP session per rep session
        |  (voice LLM)        v
        |          +------------------- Tool server (MCP) ---------------------+
        +--tools-->| tools generated from the pack + contracts/tools.json      |
                   |  READ   find_customer find_sku list_customers stock_check  |
                   |         recent_orders credit_exposure get_order_status    |
                   |  DRAFT  draft_order(customer_id, lines)  (no commit)      |
                   |  GATED  request_approval confirm_order undo_order         |
                   +----------------------------|------------------------------+
                                                v
                   ENGINE (only code that writes): drafts, validate, policy tiers,
                   commit (idempotent), undo, approvals, trace
                                                v
                   Connectors: Firestore (DistroOS), WhatsApp, (Tally later)

 Same tool server, read tools only, over HTTP (streamable MCP, bearer token):
   ADK Ops agent (S6)   Claude Desktop / any MCP client   <- never the GATED tools
```

Two things are new: (1) the model gets a small set of **semantic tools** instead of a patch protocol, and (2) the same tools
are a **real MCP server**, so other agents use them.

## 3. The tool set (by access class)

| Class | Tools | Who may call | Effect |
|---|---|---|---|
| READ (T0) | `find_customer`, `find_sku`, `list_customers`, `stock_check`, `recent_orders`, `credit_exposure`, `get_order_status` | voice model, HTTP clients | none |
| DRAFT | `draft_order(customer_id, lines[{sku_id, qty}])` | voice model | Replaces the session's draft with the full order, runs validation (stock, price, credit, duplicate, hold, value, anomaly) and returns the tier, the issues, the draft and, when T1, the engine's read-back text (`speak`). Writes nothing outside the session draft. |
| GATED | `request_approval`, `confirm_order`, `undo_order` | voice model, through the gateway's gates | Writes through the engine's transactions. `confirm_order` needs: a read-back for this draft version, a later rep turn that is a direct yes (from the gateway), approval if T2. |

Notes:
- `draft_order` always carries the **whole order**. The model keeps it in its own context (it is a language model; it has
  the conversation) and resends it with the change. The server no longer merges patches, so the slate, the evidence window,
  `heard` words and `basis` (D-65, D-69, D-72, D-79, D-82) are not needed on this path.
- The model does the arithmetic (25 kg of 5 kg bags is 5 bags, dozens, totals). The engine checks the **result** (limits,
  stock, credit, anomaly against history), not how the model got there.
- Every list-type read is bounded: `list_customers` returns a page (default 5, max 10, `offset`, `total`, `has_more`), `stock_check`
  at most 3 products, `recent_orders` at most 5 orders. A tool never returns an unbounded list into the model's context.
- Read tools return ids; `draft_order` accepts only ids that exist in the ERP. A made-up id is `NOT_FOUND`.

## 4. Trust model: what protects the system now

| Risk | Control | Where | Changed? |
|---|---|---|---|
| Model writes data itself | Only the engine writes; the model has tools, not credentials | engine | no |
| Hallucinated retailer or product | Ids must exist in the ERP; the read-back names both in words | engine | simpler |
| Noise or a wrong quantity becomes an order | The engine builds the read-back, the rep hears it, and the order commits only after a **separate spoken yes**; hard per-line limit; P-STOCK, P-CREDIT, P-VALUE, P-ANOM (quantity vs the customer's history) and owner approval still apply | engine + gateway | no (the transcript check goes) |
| "Yes" that is not a yes | The gateway checks the next final transcript after the read-back (`is_affirmative`), not the model | gateway | no |
| Agent says "done" without a commit | Claim guard (D-74) | engine + gateway | no |
| Room noise, other languages | Junk gate on language, script and SNR (D-52 without the vocabulary test) | gateway | smaller (D-77 already) |
| Read-back says something other than the draft | The engine produces the read-back text; the gateway checks the spoken words against it (already built) | gateway | no |
| A client without a rep present (HTTP MCP) | Read tools only, bearer token, no `confirm`/`approve` exposed | server | new |
| Transcript disagrees with the model's choice | **Advisory:** recorded in the trace (`transcript_mismatch`) and shown as a note in the read-back, never blocks | engine | changed (was a veto) |

Trusted context rule: the transcript, the "read-back shown" flag and the "direct yes" flag live in the gateway process. They
are passed to the server by reference inside the process and are never tool arguments. An HTTP client cannot supply them, so
over HTTP the GATED tools do not exist.

## 5. Action packs in this design

A pack stays one folder: `packs/<id>/pack.yaml` + its section of `contracts/tools.json`. Additions:

```yaml
access:                     # what the MCP server serves for this pack, by access class
  find_customer: read       # ... list_customers, stock_check, recent_orders
  draft_order: draft
  request_approval: gated   # ... confirm_order, undo_order
http_tools: [find_customer, find_sku, list_customers, stock_check, recent_orders]
```

- **Policy** (`validation_rules`, tiers, approval) is unchanged and still pack data. It runs inside `draft_order` and
  `confirm_order`.
- **Lexicon** stops being a gate. It remains useful as a hint to the matcher in `find_*` and to the Live session's speech
  context.
- **Prompt fragments** stay (role, vocabulary hint). One generic MCP prompt replaces the slate prompt: who you are, use read
  tools freely, work out quantities yourself, send the whole order to `draft_order`, speak what the tool says, never confirm
  before the rep's yes, ask a question only when two answers are really possible.
- **Handlers.** A tool is served only if the pack names it **and** a handler is registered for it
  (`app/mcp/registry.py` lists the handled names; `app.agent.tools.dispatch` is the handler and calls the engine). `distributor_orders` has all of them.
  `delivery_cod` has contract declarations but no handlers yet (X1, stretch): the server lists nothing for it until they are
  written, which fails loudly instead of half working. Adding a pack = YAML + contract entries + handlers.
- **Ops pack (`ops_agent_text`).** `list_pending_approvals`, `get_order`, `credit_exposure` are READ. `approve` and `reject`
  are owner actions through the existing `/api/approvals/{id}/resolve` with `X-Owner-Token`; they are **not** MCP tools, so
  the S6 agent cannot change anything (PRD S6 "done when" holds by construction).

### Server API (built in step 2)
- `build_server(engine, pack, gate=..., evidence=...)` is the session host's server (reads, `draft_order`, gated writes).
  The gate returns `ALLOW` or a refusal; anything else, or an exception, refuses. The host's gate (step 3) must itself check
  `is_affirmative` on the rep's turn after the shown read-back, because the engine only requires some later rep turn.
- `build_read_server(engine, pack)` serves `pack.http_tools` only and takes no gate or evidence. Give it its own engine.
- Access classes are fixed in `app/mcp/registry.py` (`REQUIRED_ACCESS`); a pack cannot re-tag a write tool as a read tool.
- Writing calls run one at a time; reads run in parallel. Gate refusals and unserved names leave trace events.

## 6. Flows around it (what stays the same)

- **Approvals.** `request_approval` -> engine creates the approval and pending order, reserves stock, sends the WhatsApp
  buttons -> owner taps (webhook) or `/erp` resolves -> engine injects `SYSTEM EVENT` into the Live session -> the model
  speaks the engine's approved read-back (the approval is bound to that draft version) -> rep says yes -> `confirm_order`.
  The model does not call `draft_order` again in between; if it does, the draft version changes and the approval is
  superseded (existing rule). No change to approvals, expiry or WhatsApp.
- **Trace.** Engine events as today. The engine already traces each tool call with its name and latency, so no separate MCP span is added. `/trace`, conversation logging
  (D-81) and `/erp` are unchanged. `draft.update` is built from the `draft_order` result (same draft object as
  `contracts/ws_protocol.md`; `confidence` per line becomes optional).
- **Claim guard, junk gate, barge-in, audio pump, WhatsApp, Firestore rules, deploy shape (one instance, in-process
  timers):** unchanged.
- **Typed sessions** use the same MCP client path, so typed and voice cannot drift.

## 7. Golden path under the new design (the failed phone case)

1. Rep: "25 kilo for Sharma ji." Model calls `find_customer("Sharma ji")` and `find_sku("atta")` together (reads).
   Result: C-001 and three atta SKUs. Model asks once: "Kaunsa atta, 5, 10 ya 20 kilo?"
2. Rep: "5 kilo wale." Model works out 25 / 5 = 5 bags and calls `draft_order(C-001, [{SKU-ATTA-5, 5}])`.
3. Engine validates (T1), builds `speak`: "Sharma General Store: 5 bag Atta 5 kg bag, total Rs 1,100." The model speaks it and
   asks "Confirm karun?"; the gateway marks "read-back shown for v1".
4. Rep: "haan." Gateway marks the yes. Model calls `confirm_order`; engine commits (idempotent), `/erp` flashes.

Questions ("what other retailers do we have", "kitna atta bacha hai") are READ calls and never touch the draft.

## 8. What gets removed or reduced (on the MCP path only)

| Code | Fate |
|---|---|
| `engine/slate.py` merge, evidence window, `basis`, `hear`, `singular` stemming for evidence | not used by `draft_order`; kept for `ORDER_TOOL=slate` until the MCP path passes |
| `confidence.py` re-ask veto | becomes advisory (trace + note); score code stays for the metrics |
| `voice.py` `_gate` junk vocabulary rule | already reduced (D-77); language/script/SNR stay |
| `claims.py`, `commit.py`, `undo.py`, `approvals.py`, policy, trace, WhatsApp | unchanged |
| `agent/tools.py` dispatch | replaced by the MCP client call; gates move into one `GateContext` |

Nothing is deleted until the MCP path passes the acceptance below. `ORDER_TOOL=mcp` selects it; `slate` stays the default.

## 9. Build order (each step tested, flag off until step 5)

1. **Registry + engine `draft_order`** (new method: upsert + validate + read-back in one engine call, ids from the ERP, no
   transcript veto, advisory mismatch note). Contract PR: `draft_order` is an additive tool declaration. Tests first.
2. **MCP server** (`app/mcp/`) from the registry, official `mcp` SDK, in-memory transport; tests list tools and call each class.
3. **Gateway as MCP client** for typed, then voice (gates in `GateContext`; claim guard and read-back check unchanged).
4. **Prompt** for the MCP toolset; run the failure sessions as regression tests (plural, kg to bags, inflected Hindi,
   yes loops, question turns) against the engine and, with you, on the phone.
5. **Flip** `ORDER_TOOL=mcp` as default only if the phone rehearsal beats the slate path; otherwise keep slate for the demo.
6. **HTTP `/mcp`** read-only with a bearer token; point the ADK Ops agent at it (S6) and show Claude Desktop calling
   `stock_check`.
   *Status 1 Dec 2026:* the endpoint is built (D-87, `app/mcp/http.py`); the Ops agent is not.

Estimate: steps 1 to 4 about two days of work; 5 needs one phone session from you; 6 about half a day.

## 10. Acceptance (measured, not asserted)

- Phone sessions replayed from the three traces above: each ends in a read-back without a tool-less question loop.
- `engine-reviewer` finds no path where a write happens without read-back and a separate yes, and none where an HTTP client
  reaches a GATED tool.
- Golden path (`scripts/golden_path.py`) passes 13 of 13 on the MCP path, locally and on Cloud Run.
- First-audio latency not worse than today's median (about 0.6 s system, 1.3 s perceived); tool rounds per order counted.
- No transcript check can block a read-back (a test that feeds a mismatching transcript and expects a read-back with a note).

## 11. Risks and honest limits

- **Wrong quantity that is plausible.** With the transcript veto gone, a misheard "5" for "15" is caught only by the
  read-back, the rep's yes and the history check (P-ANOM). The old design caught some of these earlier; it also blocked
  correct orders. The read-back text states quantities in words and the model is told to say them slowly.
- **Model resends a stale order.** `draft_order` is full-replace, so a forgotten line disappears. Mitigation: the result
  returns the current draft and the model is told to start from it; every change produces a new read-back.
- **Deadline (6 Dec).** Steps 1 to 4 fit; HTTP `/mcp` and S6 are the first to cut. The slate path remains the fallback.
- **`mcp` SDK version vs `google-genai`.** The Live SDK already understands MCP sessions; our gateway calls the session
  itself (it must keep its gates), so only the `mcp` client/server packages are added.
- Not verified yet: Live-model behaviour with the new toolset. Only a phone session shows that.

## 12. Decisions needed from the owner

1. Approve `draft_order` as an additive contract tool (step 1).
2. Confirm the safety change already chosen: ids from tools + engine read-back + the rep's separate yes; transcript mismatch
   advisory only.
3. Approve exposing read-only tools over HTTP with a bearer token (step 6), and pointing the S6 Ops agent at it.
4. Keep `slate` as the default until a phone session passes on `mcp`.
