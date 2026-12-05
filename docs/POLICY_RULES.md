# Policy rules (engine)

Tiers decide how much autonomy the agent has. The engine computes the tier. The model only reports it.

| Tier | Meaning | Who acts |
|---|---|---|
| T0 | Read only (lookups, status) | Agent, no gate |
| T1 | Normal write, reversible | Agent after read-back + rep "yes" |
| T2 | Out-of-policy write | Agent after read-back + rep "yes" + **owner approval** |
| T3 | Blocked | Nobody. Agent explains why and suggests the fix |

A draft's tier is the **highest** tier among its issues. No issues = T1.

## Order rules (pack: distributor_orders)
| ID | Check | Tier | Spoken explanation (agent paraphrases in the rep's language) |
|---|---|---|---|
| P-STOCK | `sku.stock - sku.reserved >= qty` for every line | T1 pass, otherwise **T3** for that line | "Atta ka stock sirf 18 bag hai." Offer: reduce qty or substitute (`substitute_sku_id`) |
| P-PRICE | line price equals master price | T1 | Engine always uses master price, never a spoken price. If the rep says a different price, say the master price. |
| P-HOLD | `customer.status == active` | T3 | "Ye retailer hold par hai." |
| P-DISC | `sku.status == active` | T3 | "Ye item band ho gaya hai." Offer substitute |
| P-DUP | same customer + same SKU set within 30 minutes and status in (`confirmed`, `pending_approval`) | T2 | "Ye order 6 minute pehle bhi aaya tha, dobara daalna hai?" Rep must say yes, then the owner approves like any T2 |
| P-CREDIT | `outstanding + order_total <= credit_limit` | T2 | "Credit limit 40,000 hai, is order ke baad 46,500 ho jayega." |
| P-VALUE | `order_total <= 50,000` | T2 | "Bada order hai, approval chahiye." |
| P-ANOM | for each line: `qty <= 5 x avg_line_qty_by_sku[sku]` when history exists | T2 | "Sharma ji aam taur par 10 bag lete hain, 100 sahi hai?" Triggers a re-ask first (confidence), approval only if the rep repeats it |

### Duplicate handling
MVP: P-DUP is plain T2 (rep confirms, owner approves). No "acknowledge duplicate" shortcut. Keep it simple.

## Delivery rules (pack: delivery_cod)
See `packs/delivery_cod/pack.yaml`. D-OWNED and D-COD-MAX are T3. D-COD-LOW (collected < expected) is T2 and needs a note.

## Confidence scoring
Per draft slot (customer, each sku, each qty): `confidence = sum(weight_i * signal_i)`, weights from the pack.
| Signal | How to compute | Range |
|---|---|---|
| entity_match | fuzzy/phonetic score of the best match; subtract 0.2 if second best is within 0.1 | 0-1 |
| transcript_agreement | does the number/name in the tool arg appear in the final input transcript (digits or number words, Hindi/English/Tamil)? 1 if yes, 0 if no, 0.5 if transcript missing | 0 / 0.5 / 1 |
| history_plausibility | 1 if qty within 0.2x-3x of customer's average for that SKU, 0.5 within 0.1x-5x, else 0; 0.7 if no history | 0-1 |
| snr | map client `snr_db`: >=15 dB -> 1, 5 dB -> 0.5, <=0 -> 0 (linear between) | 0-1 |

Slots under `reask_below` (0.70) are returned in `low_confidence_slots`. The agent re-asks **only that slot** ("Atta 25 bag ya 15 bag?"), not the whole order.

## Read-back rule (non-negotiable)
`confirm_order` succeeds only if all are true:
1. `readback` was called for the **current draft version**
2. `rep_confirmed == true`
3. The latest final user transcript after the read-back is not empty and was produced after the read-back timestamp (the engine checks `last_user_turn_at > readback_at`)
4. State is `validated` and tier is not T3
5. If tier is T2: approval exists with status `approved` for this draft version (after the owner approves, the engine books the order itself; this rule then applies to the rep's own `confirm_order` only)

Any draft edit resets 1 and 5 (a new version needs a new read-back and, if T2, a fresh approval).

## Entity disambiguation (initial settings, D-63)

The active pack supplies the weights and margins separately for customers, SKUs, deliveries and pending approvals. Candidates must already be in the applicable catalog, driver or owner scope. A named query requires text evidence. Exact candidate IDs take priority. The resolver sums the weighted text match, current-day route match, relative history frequency, recency and last mention. Frequency is the candidate's count divided by the highest count in the candidate set. Recency is `1 / (1 + age in days)` for a known date up to the supplied day. Missing signals contribute zero.

Proceed only when the top text score meets the configured floor and both the text lead and weighted lead meet the proceed margin. A weighted lead meeting the yes/no margin prompts the rep to confirm the top candidate. Otherwise ask for more detail. A single candidate is compared with a zero-score runner-up. Proceeding names the choice in read-back and does not grant write authority.

A usual SKU quantity may be suggested from trusted history by asking the rep to confirm it. It never becomes a draft quantity automatically. A quantity the model calculates (D-79, for example 25 kg of 5 kg bags is 5 bags) is accepted only when every number in its `basis` was said by the rep in the last three turns or is in the product name, the sum equals the quantity, and the turn has rep words; the read-back says `(calculated from 25 divided by 5)`. A number from history is not one the rep said, so "same as last time" is a question to the rep. The resolver does not infer prices, amounts or credit figures.

## Idempotency
`idempotency_key = sha256(session_id + draft_id + draft_version)`.
Replayed `confirm_order` returns the original order with code `IDEMPOTENT_REPLAY`, `ok: true`.

## Commit transaction (single Firestore transaction)
1. check idempotency doc missing
2. re-read stock for every SKU, fail with `OUT_OF_STOCK` if short
3. create `orders/{id}` (`confirmed`)
4. decrement `skus.stock`, write `stock_movements`
5. write `ledger` debit, increase `customers.outstanding`
6. write `idempotency/{key}`
After commit (outside transaction): trace event, `order.update`, retailer WhatsApp.

## Undo (reversal)
Allowed when order status is `confirmed` (not `delivered`). One transaction: order -> `undone`, ledger `reversal` entry (reverses the debit),
`customers.outstanding` decreased, `stock_movements` `undo` with positive delta, stock incremented. Retailer gets a WhatsApp "order cancelled" message.

## Approval flow
1. `request_approval` creates `approvals/AP-xxxx` (`pending`), order `pending_approval`, stock **reserved** (increase `skus.reserved`), WhatsApp interactive message to the owner.
2. Owner taps Approve/Reject (webhook) or clicks in `/erp`. Both call the same engine function `resolve_approval`.
3. The rep's draft is handed over to the owner (D-91): the rep may start another order, and ending the session does not withdraw the approval.
4. Approve: the engine books the held order at once (`commit_approved`, same transaction and idempotency key as `confirm_order`). The owner's tap is the human gate; the rep is **not** asked for a second read-back. The server tells the rep if the session is open. If booking fails (stock, hold, outage) the approval stays `approved`, the order stays `pending_approval`, and a second tap retries it. Reject: reservation released, order `rejected`.
5. Timeout (2 hours, pack `approval.timeout_minutes`): approval `expired`, reservation released, rep notified if the session is open and the owner gets a receipt. An approved order that never booked is released (`released_at`) without rewriting the approval. Timers live in the server process and are re-armed from Firestore at startup.
