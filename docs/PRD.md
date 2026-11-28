# PRD: VaaniFlow

## 1. One-liner
A rep speaks a retailer's order in Hinglish. The agent understands it, checks stock, price, credit and duplicates, reads it back,
asks the owner to approve if it is out of policy, commits it to the distributor's system, and confirms to the retailer on WhatsApp.

## 2. Users and setting
- **Rep (Ravi, R-01):** field sales executive, at a retailer's counter in a noisy bazaar, one hand busy, phone + earbud. Speaks Hindi-English mix.
- **Owner (Anand sir, O-01):** distributor owner. Approves exceptions on WhatsApp (tap) or in DistroOS.
- **Retailer (Sharma ji, C-001):** receives a WhatsApp confirmation in Hindi.
- **Driver (Imran, D-01):** second pack only. Confirms deliveries and records cash on delivery.

## 3. Problem
Orders are scribbled or sent as WhatsApp voice notes, then re-keyed by back office later. Result: wrong SKUs, duplicate orders,
credit limits breached after dispatch, next-day order lag.

## 4. Scope: golden path (MUST)
One order, spoken once, end to end:
1. Rep opens `/rep`, taps start. Agent greets in Hinglish.
2. Rep: "Sharma ji ke yahan 20 bag atta aur 10 case Parle-G likh do." Agent resolves the customer (route-aware), creates a draft.
3. Agent reads back. Rep **interrupts and corrects**: "nahi, atta 25 bag." Draft updates in place.
4. Engine validates: stock ok, price ok, no duplicate, **credit would reach Rs 46,500 against a limit of Rs 40,000** -> requires approval.
5. Agent tells the rep, asks "Anand sir se approval maangu?" Rep: "haan". WhatsApp interactive message (Approve / Reject) goes to the owner.
6. Owner taps Approve. Agent (proactively) says the approval came, reads the final order back, rep says "haan".
7. Engine commits atomically: order, ledger debit, stock decrement. `/erp` row flashes. Retailer gets a Hindi WhatsApp confirmation.
8. `/trace` shows every step with latency and the human gate.

## 5. Requirements by priority
**MUST (the demo video fails without these)**
- M1 Native voice-to-voice via Gemini Live (raw `google-genai` Live client, D-55), barge-in works, Hinglish understood.
- M2 Spoken correction edits the draft in place.
- M3 Engine validation: stock, price, credit, duplicate. Policy tiers per `docs/POLICY_RULES.md`.
- M4 Human approval over WhatsApp (real Cloud API) with an Approvals page in `/erp` as fallback.
- M5 Real backend writes to Firestore, visible live in `/erp` (orders, ledger, stock).
- M6 Live trace with per-step latency and first-audio latency.
- M7 Read-back before every commit. No commit without it.
- M8 Idempotent commit.
- M9 Completion-claim guard: if the agent says an order is done or confirmed and no `confirm_order` succeeded in that turn, the gateway flags it in the trace, shows it on `/rep`, and injects a correction to the agent.

**SHOULD**
- S1 Undo ("wapas karo") as a reversal entry.
- S2 Targeted re-ask of a doubtful slot under noise (number or name only).
- S3 Retailer confirmation in Hindi on WhatsApp (service window trick, see `docs/SETUP.md`).
- S4 ROI meter (cost per order, time saved) on `/trace`.
- S5 Voice summary audio to the owner on WhatsApp.
- S7 Duplicate-order guard conversation ("ye order 6 minute pehle bhi aaya tha").

**COMMITTED (S6, promised in the idea deck)**

- Ship a minimal read-only ADK text Ops agent on Google Cloud. Support a daily summary of selected orders and customers plus pending approvals. Use `get_order`, `credit_exposure` and `list_pending_approvals` from the engine's existing tool surface. The agent has no write tools or direct system-of-record access. Model proposes, engine disposes.
- **Done when** the deployed agent returns the summary for synthetic demo data, the results match the engine's records, and an attempted approval or order change leaves the records unchanged.
- **Fallback** if S6 cannot be built in time, revise the idea deck wording before 6 Dec 2026 so it reflects what ships. Gemini Enterprise registration depends on access after shortlisting (D-56, OQ-3).

**STRETCH (cut first)**
- X1 Delivery & COD pack hot-swap (proves portability).
- X2 Second language (Tamil/Tanglish or another a team member can verify).
- X3 Part-approve (engine trims the order to fit the credit limit).
- X4 Offline draft queue.
- X5 Real Tally/Zoho adapter.

**Cut list is binding.** If time runs out, cut from the bottom. Never cut a MUST to add a STRETCH.

## 6. Non-goals
Authentication beyond a shared demo token, multi-tenant admin, payments, real ERP integration, native mobile app, analytics beyond the ROI meter and the S6 summary.

## 7. Success metrics (measured by `docs/TEST_PLAN.md`, shown in the demo)
- Two latency metrics, both reported (see D-15):
  - `first_audio_ms` (system latency): client end-of-speech detection -> first audio byte at the gateway. Median <= 1.0 s. SP1 real-mic measure: about 0.6 s.
  - `perceived_latency_ms`: last sound the rep made -> first audio byte. It includes the page's 700 ms silence wait. Median <= 1.5 s. SP1 real-mic measure: about 1.3 s.
- Orders fully automated (no human beyond the rep): >= 85% of test orders (approval cases excluded from the denominator).
- Line-item accuracy on the voice test set: >= 98%.
- False commits (committed without a valid read-back): 0.
- False completion claims (the agent says an order is done or confirmed with no successful `confirm_order`): 0 reach the rep without a flag.
- Cost per completed order: reported from real usage on `/trace` (model estimate: about Rs 4.6).

## 8. Scoring map (microsite rubric -> what we ship)
| Criterion (weight) | What it rewards | Our artifact |
|---|---|---|
| Use case and business impact (20%) | Real problem, adoption | Distributor field sales story, ROI meter, unit economics model in the idea deck |
| Gemini Enterprise capability (25%) | Depth and correctness of usage, agentic design | Raw Gemini Live client on Cloud Run with function calling, barge-in, parallel tool calls and a policy-driven agent loop. Read-only ADK Ops agent (S6), with Gemini Enterprise registration subject to access after shortlisting. |
| Product quality and execution (25%) | Works, how built, demo completeness | Golden path working live, DistroOS, trace, tests, replay harness |
| Innovation and presentation (20%) | Originality, clear demo video | Glass-box trace, risk-tiered autonomy, undo, Action Packs; 1-2 minute video per `docs/DEMO_SCRIPT.md` |
| User generated content (10%) | Build-in-public reach | `docs/SOCIAL_PLAN.md` |

## 9. Open items (do not block build)
- Gemini Enterprise environment access and registration after shortlisting (D-56, OQ-3).
- Work-email eligibility for all three members (D-56, OQ-4).
