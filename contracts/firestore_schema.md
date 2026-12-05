# Firestore schema (DistroOS + engine)

All amounts: integer INR rupees. Timestamps: Firestore `Timestamp` (UTC). IDs are doc IDs.
Browser (`/erp`, `/trace`) has read-only access via security rules. All writes via the API (Admin SDK).

## Business collections (written only by `engine`)
**customers/{customer_id}** `C-001`
`name`, `aliases[]` (spoken variants incl. Devanagari), `route` (int), `area` (the neighbourhood or road the rep names, e.g. `SV Road`), `address` (one line, shown to the rep when asked), `credit_limit`, `outstanding`, `overdue`, `status` (`active|on_hold`), `language` (`hi|en|ta`), `whatsapp` (E.164, from env for demo), `avg_line_qty_by_sku` (map sku_id -> number), `created_at`

**skus/{sku_id}** `SKU-ATTA-10`
`name`, `aliases[]`, `unit` (`bag|case|carton`), `price`, `stock`, `reserved`, `status` (`active|discontinued`), `substitute_sku_id?`

**orders/{order_id}** `A-1042`
`customer_id`, `rep_id`, `session_id`, `status` (`pending_approval|confirmed|rejected|undone|delivered|delivery_failed`), `lines[]` {sku_id, name, qty, unit, price, line_total}, `total`, `approval_id?`, `idempotency_key`, `created_at`, `confirmed_at?`, `source` (`voice`), `readback_version`

Optional `dispatched_at` is the UTC Firestore Timestamp when the order was dispatched. Its presence makes the order ineligible for undo.

Optional `replaces` (order ID) and `replaced_by` (order ID): when a confirmed order is undone and the rep re-enters it, the new order carries `replaces` = the undone order and the undone order carries `replaced_by` = the new order. Written by the engine on re-entry (D-66); a single linked transaction is later work.

**ledger/{entry_id}**
`customer_id`, `order_id`, `type` (`debit|credit|reversal`), `amount`, `reason`, `created_at`, `reverses?` (entry_id)

**stock_movements/{id}**
`sku_id`, `order_id`, `delta` (negative = out), `reason` (`order|reserve|release|undo`), `created_at`

**approvals/{approval_id}** `AP-0007`
`order_id`, `customer_id`, `reason_code`, `status` (`pending|approved|rejected`), `requested_by` (rep), `approver` (`O-01`), `sent_via` (`whatsapp|erp`), `wa_message_id?`, `created_at`, `resolved_at?`, `resolved_via?`

Additive fields written by `request_approval`: `language` (`en|hi|ta|hinglish|tanglish`, from the session's `start` frame; the language of every WhatsApp message about this approval and its order), `session_id`, `draft_id`, `draft_version` (the exact draft version this approval covers; the commit transaction rejects any other), and written later `committed_at` (the engine booked the order) or `released_at` (the owner approved but the order never booked, so it was released at the timeout; the approval itself is not rewritten). `resolved_via` is `whatsapp`, `erp`, `timeout` or `superseded` (see below). A timeout or withdrawal sets `status` to `rejected`, so the `status` enum is unchanged. Approving makes the engine commit the held order at once, with no further read-back from the rep, and writes `committed_at` on the approval; the order was `pending_approval` with its stock reserved until then. Every other resolution sets the order `rejected` and releases the reservation (`stock_movements` `release`). The rep may start another order while an approval waits; ending the session does not withdraw it. `superseded` now means only that the rep edited the draft the approval covers. `timeout` is 2 hours without an answer (pack `approval.timeout_minutes`, 120), or a tap after that.

**deliveries/{order_id}** (pack 2)
`driver_id`, `status` (`assigned|delivered|failed|rescheduled`), `delivered_lines[]`, `cod_expected`, `cod_collected`, `cod_mode`, `exception?`, `updated_at`

**idempotency/{key}** `order_id`, `created_at`

**counters/{name}** for ID generation (`orders`, `approvals`, `drafts`).

## Session and trace collections
**sessions/{session_id}**
`rep_id`, `pack`, `model`, `started_at`, `ended_at?`, `draft` (current draft object), `last_readback_version?`, `readback_at?`, `last_user_turn_at?`, `noise` {level_db, snr_db}, `usage` {audio_in_s, audio_out_s, est_cost_inr}

**trace_events/{event_id}** (ordered by `ts`)
```
session_id, ts, kind, actor, name, status, latency_ms, detail{}
kind   : heard | tool_call | tool_result | policy | human_gate | commit | speak | notify | error
actor  : agent | rule | human | system
status : ok | warn | gate | error
```
`/trace` queries `trace_events` where `session_id == X` order by `ts`. Needs composite index `session_id ASC, ts ASC`.

## Security rules (demo)
```
match /{document=**} { allow read: if true; allow write: if false; }
```
Synthetic data only. Do not store real phone numbers in Firestore: keep the demo WhatsApp numbers in env/Secret Manager and put only masked values (`+91*****1234`) in documents.

## Indexes
- `trace_events`: (`session_id` ASC, `ts` ASC)
- `orders`: (`customer_id` ASC, `created_at` DESC) for duplicate check
- `approvals`: (`status` ASC, `created_at` DESC)
