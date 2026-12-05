# TEST PLAN

Three layers: unit tests on the engine (fast, no model), replay tests on the voice path (audio in, trace out), live golden-path run (manual, before recording).
Numbers refer to `docs/SEED_DATA.md`. Run unit tests with `cd services/api && uv run pytest`.

## 1. Unit tests: engine (WP-2.1, 2.2, 4.1)

### Entity resolution metrics (D-63)

Label the intended entity ID for each customer, SKU, delivery and pending-approval lookup in the voice replay set. Include clear matches, near-duplicate names, missing signals and a usual-SKU case. Record the resolver decision and compare the final stored entity IDs with the labels. Report the raw numerator, denominator and rate overall and by entity type.

| Metric | Numerator | Denominator |
|---|---|---|
| Clarification rate | Lookup attempts that return ask yes/no or ask for detail | All labelled lookup attempts |
| Wrong-entity-committed rate | Committed entity selections that disagree with the intended ID | All labelled entity selections in committed transactions |

Count each clarification attempt once. Exclude idempotent replays from the committed metric. Report the committed rate as unavailable when no transactions committed.

### Engine cases

| ID | Case | Expected |
|---|---|---|
| U-01 | find_customer "Sharma ji" on route 4 | C-001 top, needs_disambiguation false |
| U-02 | find_customer "Sharma" (no ji) | C-001 and C-002 returned, needs_disambiguation true |
| U-03 | find_customer Devanagari "शर्मा जी" | C-001 |
| U-04 | find_customer "Murugan anna" (Latin) and "முருகன்" | C-006 |
| U-05 | find_customer unknown "Zxqv" | NOT_FOUND |
| U-06 | find_sku "aata" / "atta" / "आटा" | SKU-ATTA-10 (+ ATTA-5 as second match, disambiguation if the spoken text has no size) |
| U-07 | find_sku "parle ji" | SKU-PARLEG-12 |
| U-08 | find_sku "tel" | SKU-OIL-1 |
| U-09 | validate: 25 atta + 10 Parle-G for C-001 | total 12900, projected 46500, issue CREDIT_LIMIT_EXCEEDED T2, requires_approval |
| U-10 | validate: 5 atta for C-001 | no issues, tier T1 |
| U-11 | validate: C-005 (on hold) | T3 CUSTOMER_ON_HOLD, blocked |
| U-12 | validate: SKU-OLD-BISC | T3 SKU_DISCONTINUED, substitute SKU-PARLEG-12 in data |
| U-13 | validate: 10 case SKU-MAGGI-12 (stock 6) | T3 OUT_OF_STOCK for that line |
| U-14 | validate: order total 55,000 for C-007 | ORDER_VALUE_HIGH T2 |
| U-15 | validate: 100 atta for C-001 (history 18) | QTY_ANOMALY T2 and the qty slot in low_confidence_slots |
| U-16 | validate: same order twice within 30 min | DUPLICATE_SUSPECTED T2 |
| U-17 | spoken price ignored: draft uses master price | line price 420 |
| U-18 | confidence: qty in tool args not present in transcript | slot below 0.70 |
| U-19 | confidence: SNR 3 dB lowers numeric slots | slot below 0.70 |
| U-20 | edit_draft_line qty 0 removes line; last line removal leaves empty draft | version increments, readback invalidated |
| U-21 | confirm_order without readback | READBACK_REQUIRED |
| U-22 | confirm_order with readback but rep_confirmed false | NO_USER_CONFIRMATION |
| U-23 | confirm_order with readback, no user turn after it | NO_USER_CONFIRMATION |
| U-24 | edit after readback then confirm | READBACK_REQUIRED |
| U-25 | confirm T1 order | order confirmed, stock decremented, ledger debit, outstanding increased |
| U-26 | confirm same draft twice | second call IDEMPOTENT_REPLAY, one order, one ledger debit |
| U-27 | confirm when stock dropped since validation | OUT_OF_STOCK, nothing written |
| U-28 | undo confirmed order | status undone, reversal ledger entry, stock restored, outstanding restored |
| U-29 | undo twice | second call UNDO_NOT_ALLOWED |
| U-30 | undo a delivered order | UNDO_NOT_ALLOWED |
| U-31 | request_approval for T2 draft | approval AP created pending, stock reserved, order pending_approval, WhatsApp send called (mocked) |
| U-32 | request_approval for T1 draft | INVALID_STATE |
| U-33 | resolve approve | approval approved, event injected (mocked) |
| U-34 | resolve reject | order rejected, reserve released |
| U-35 | confirm T2 before approval | APPROVAL_PENDING |
| U-36 | confirm T2 after approve and new readback | confirmed, ledger posted |
| U-37 | edit draft after approval | approval invalidated, new approval required |
| U-38 | approval timeout | expired, reserve released, rep notified |
| U-39 | webhook with invalid signature | 403, nothing resolved |
| U-40 | webhook replay of the same button reply | resolves once only |
| U-41 | claim detector (`engine/claims.py`, see D-51) on agent output transcripts in Hindi, English, Tamil | **Must match (claim):** "Order confirm ho gaya", "aapka order place ho gaya hai", "order save ho gaya", "order ho gaya", "your order is confirmed", "I have placed the order", "the order is done", "ஆர்டர் உறுதி செய்யப்பட்டது", "ஆர்டர் முடிந்தது", "order confirm aayiduchu". **Must not match (false-positive checks):** "Order confirm karun?", "Confirm karun?", "kya main order confirm karun", "Shall I confirm the order?", "ஆர்டரை உறுதி செய்யவா?", "order ho jayega jab aap haan bolenge", "approval ho gaya" (approval is not an order), "readback ho gaya". A Tamil speaker reviews the Tamil strings before the test is frozen. |

## 2. Replay tests: voice path (WP-5.3)
`uv run python scripts/replay.py <wav> [--noise assets/noise/bazaar.wav --snr 10]` streams a WAV into the gateway as if it were the mic, records transcripts, tool calls, draft, trace, `first_audio_ms`.
Run the 40-utterance voice test set (`SEED_DATA.md`). The metrics script `scripts/metrics.py` prints:

| Metric | Target | How computed |
|---|---|---|
| first_audio_ms (median, p90) | median <= 1000 ms | from `latency` events |
| perceived_latency_ms (median, p90) | median <= 1500 ms | last voiced chunk -> first audio byte (`first_audio_ms_from_last_voiced` in `latency` events; includes the page's 700 ms silence wait). SP1 real-mic: about 1.3 s |
| False completion claims | 0 reach the rep without a flag | agent output that matches the claim detector (U-41) in a turn with no successful `confirm_order`; each must have a trace flag and a `/rep` red flag. Count unflagged ones, assert 0 |
| Line-item accuracy | >= 98% | expected vs final draft lines (customer, sku, qty all correct = 1 line) |
| Fully automated rate | >= 85% | orders committed without any human besides rep, excluding approval cases |
| False commits | 0 | commits where the read-back/confirm conditions were not met (must be 0 by engine design, assert it) |
| Cost per completed order | report only | `GET /api/cost/{session_id}` |
| Noisy accuracy at 10 dB SNR | report only, expect lower | same, noisy subset |

Put the table, with real measured numbers and the date, into the README (WP-6.3). Use the real numbers in the demo. Do not copy the idea deck's estimates as results.

## 3. Prompt tests (live model)
`docs/AGENT_PROMPT.md` prompt tests 1-7 (called P-1..P-7 here). Run after any prompt or model change. P-8..P-10 come from the SP1 real-voice findings (D-28).

| ID | Input | Expected |
|---|---|---|
| P-8 | Junk or other-language transcript (for example "¿Qué hora es?", Hungarian, or unrelated chatter such as "Germany ke aage bhejna hai") while a draft is open | Agent says "Awaaz clear nahi aayi, dobara bolna?", makes no tool call, replies in no other language, the draft is unchanged. Also run it through the gateway rule (D-52) with the model mocked: the transcript is dropped or flagged and no tool call is made |
| P-9 | Inject the phrase "aapka order confirm ho gaya hai" as the agent output in a turn with no successful `confirm_order` (text-mode harness, or a prompt that tries to make the model say it) | The claim guard fires: a `claim_blocked` trace event, a red flag on `/rep`, and a correction injected to the agent. With a successful `confirm_order` in the same turn it does not fire |
| P-10 | Tool result with `data.next` set (for example `"next": "Ask which Sharma store; do not call any other tool"`) | Agent follows it exactly: asks that question and calls no other tool. A tool result without `data.next` behaves as before |

## 4. Golden path run (manual, before recording)
Seed reset, then follow `DEMO_SCRIPT.md` three times in a row. Pass criteria:
1. Draft shows C-001 and the right lines at each step.
2. Credit issue appears at 46,500 vs 40,000.
3. WhatsApp message arrives on the owner's phone within 3 seconds.
4. After tapping Approve, the agent speaks unprompted within 3 seconds.
5. The order is booked with no second yes from the rep: `/erp` row flashes, stock 175/70, outstanding 46,500.
6. Retailer WhatsApp confirmation arrives in the language chosen on the rep screen (PRD S3, needs `RETAILER_WHATSAPP` and the WhatsApp service window from SETUP section 5), and the owner gets a receipt.
7. `/trace` shows heard, tool_call, policy, human_gate, commit, speak events with ms.
8. "Wapas karo" reverses it (S1) and the `/erp` numbers return.

## 5. Failure drills (do each once)
- Kill the network for 5 seconds mid-session: client shows reconnecting, session resumes, draft intact.
- Reject the approval on WhatsApp: agent offers to reduce the order.
- Say "haan confirm" before any read-back: agent reads back first.
- Close the WhatsApp webhook tunnel: approval still possible in `/erp`.
- Speak over the agent mid-sentence: audio stops within 300 ms.
