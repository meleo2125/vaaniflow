# DECISIONS (locked unless marked provisional)

| ID | Decision | Why |
|---|---|---|
| D-01 | Problem statement PS 02. Vertical: FMCG distributor field sales (order capture + credit control). | Richest exceptions (credit, stock, duplicate) -> best fit for approvals, undo, trace. |
| D-02 | Working product name: VaaniFlow. Team: Context Overflow. | Name is changeable, used only in UI strings. |
| D-03 | Monolith: one Python FastAPI service + one React/Vite app with 3 routes (/rep, /trace, /erp). | 3 devs, little time. Fewer deploys. |
| D-04 | **Provisional:** ADK Live (bidi) on Cloud Run. Fallback: raw `google-genai` Live. Decided by spike SP1. Model ID from env `LIVE_MODEL`. | Docs disagree on which Live model is GA in which place. Do not hard-code. |
| D-05 | Firestore (Native) as DistroOS store; emulator locally. Browser reads via listeners, all writes via API. | Live updates for free, no reload needed. |
| D-06 | WhatsApp Cloud API with Meta developer test number. Approvals use interactive reply buttons inside the 24h service window (owner messages the test number first). | Avoids template approval and business verification. Verify recipient limits in the dashboard. |
| D-07 | Core language: Hinglish. Second language is STRETCH (X2) and only if someone can verify it by ear. | Brief accepts code-switched speech as the multi-language proof. |
| D-08 | Synthetic data only. No employer or client data. | Hackathon Terms. |
| D-09 | Contracts first. Ownership by directory (see CLAUDE.md). | Parallel Claude Code sessions without collisions. |
| D-10 | No dated schedule. Work is an ordered ladder where every level is demoable (see PLAN.md). Only fixed date: 6 Dec 2026 11:59 PM IST. | Team builds when time is available. |
| D-11 | **Open:** Gemini Enterprise. Core = Agent Platform deployment. Ops agent registration (S6) only if organisers confirm app access. Slide 9 of the idea deck to be updated after their reply. | Rubric gives 25% to Gemini Enterprise capability, meaning unclear. |
| D-12 | Money = integer INR rupees. Quantities = integers. | No float bugs. |
| D-13 | Undo = reversal entries (ledger credit, stock increment, order status `undone`). Allowed while status is `confirmed` and not dispatched. | Audit trail. |
| D-14 | Demo speech uses "bag" and "case" units. Idea-deck wireframe wording ("kilo") is illustrative. | Avoids unit ambiguity in the golden path. |
| D-15 | Latency definition: `first_audio_ms` = client `speech_end` timestamp -> first outbound audio chunk at the gateway. | One measurable number for the trace and video. |
| D-16 | Part-approve is STRETCH. Approve / Reject only for MUST. | Scope. |
| D-17 | Demo parties: Rep Ravi (R-01), Owner Anand (O-01), Retailer Sharma General Store (C-001), Driver Imran (D-01). | Matches idea deck. |

## Open questions (do not block)
- OQ-1 Organiser reply: meaning of "built on Gemini Enterprise"; AI Studio acceptable in dev; credits scope and timing; work-email eligibility; submission contents; Demo Day dates (18-19 vs 22-23 Dec).

- OQ-2 (model ID): Google's `gemini-live-api-dev` skill (checked 28 Nov 2026) recommends `gemini-3.1-flash-live-preview` and lists some 2.5 native-audio previews as deprecated. Earlier notes mentioned `gemini-3.8-live`. SP1 must settle this by calling the models list for our key and project.
