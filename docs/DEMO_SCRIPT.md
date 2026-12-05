# DEMO SCRIPT

Two outputs: (A) a 1-2 minute video for the submission (hard limit 2:00, target 1:50), (B) a longer live walkthrough for Demo Day if shortlisted (7 minutes + 3 Q&A, section 4).
Numbers are from `docs/SEED_DATA.md`. Reset data before every take: `POST /api/seed/reset` (needs `ALLOW_SEED_RESET=true` on the server and the demo token; section 7). Send "hi" from the owner's phone to the WhatsApp test number first (24h window).
Run the final demo on Google Cloud. Show the deployed HTTPS URL and the owner's real WhatsApp Approve tap in the recording and live walkthrough (D-56).

## 1. Setup for recording
- Screen layout (one screen recording, 1920x1080): left 40% `/rep` on a phone-sized frame; right 60% split: top `/erp` Orders + Customers, bottom `/trace`. Owner's phone filmed or mirrored for the WhatsApp moment (screen mirror, or a second device recorded separately and cut in).
- Headset mic, quiet room. Do a clean take; noise proof goes in the metrics slide instead.
- Voice: Mukesh as Ravi (Hinglish). Owner's phone: Sumit taps. Piyush records and edits.
- Confirm the Meta app can receive real taps at the deployed webhook. The account-level subscription to the sender's WhatsApp Business Account was needed for real taps in SP2 (D-30–D-35). Check the subscription and rehearse once on the verified owner's phone.

## 2. Video script (1:50)
| Time | On screen | Voice (narration or speech) |
|---|---|---|
| 0:00-0:08 | Title card: "VaaniFlow: say it, and it's done." Team name | Narration: "Field reps still scribble orders. We let them just say it." |
| 0:08-0:22 | Show the deployed Google Cloud URL in the browser, then tap start on `/rep`. Transcript appears, draft card fills (Sharma General Store, 8 bag atta, 10 case Parle-G, total 5,760) | Ravi: "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do." Agent reads back. |
| 0:22-0:32 | Ravi interrupts the read-back. Audio stops. Draft updates to 25 bag (total 12,900) | Ravi: "Nahi, atta 25 bag." The agent then says the credit limit is exceeded and offers to ask the owner (next row). |
| 0:32-0:48 | `/trace` lights up: tool calls in parallel, policy event: credit 46,500 vs limit 40,000, tier T2 | Narration: "The model proposes. Our engine checks stock, price, credit, duplicates. Credit limit breached." Agent: "Credit limit paar ho raha hai. Anand sir se approval maangu?" Ravi: "Haan." |
| 0:48-1:05 | Owner's phone: WhatsApp message with Approve/Reject. Tap Approve. `/trace` shows human_gate | Narration: "A human stays in the loop where it matters, on WhatsApp." |
| 1:05-1:20 | Agent speaks on its own: "Approval aa gaya. Order A-1042 confirmed, Sharma General Store, total Rs 12,900." Ravi does not need to say anything: the owner's tap is the gate | Narration: "The owner's tap books the order. The model never writes to the system of record." |
| 1:20-1:35 | `/erp`: new order row flashes, stock 175/70, outstanding 46,500. The owner gets a receipt and the retailer a confirmation on WhatsApp, in the language picked on the rep screen | Narration: "Ravi can already be on the next order while the owner decides." |
| 1:35-1:44 | Ravi: "Wapas karo." Order status undone, ledger reversal row, numbers restore | Narration: "Everything is audited and reversible." |
| 1:44-1:52 | Trace summary and measured cost per order. Label the SP1 real-mic medians (D-22): **614 ms** from client speech-end detection to first audio, **1,330 ms** from last voiced chunk to first audio (includes the 700 ms silence wait). Pack switcher: Delivery & COD (only if X1 done) | Narration: "Swap the Action Pack and the same engine runs any field workflow. VaaniFlow, built on Gemini." |
| 1:52-2:00 | End card: team, repo link, #BuildwithGemini | |

Cut order if over time: drop pack switcher, then undo, then retailer WhatsApp.

## 3. Exact lines for Ravi (practice these, keep them natural)
1. "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do."
2. (interrupting the read-back) "Nahi, atta 25 bag."
3. "Haan, maang lo." (when asked about approval)
4. "Wapas karo." (undo, after the owner's tap booked the order)
Why 8 bags first, and why "das kilo": the money is 33,600 outstanding + 8 x 420 + 10 x 240 = 39,360, under the 40,000 limit, so the first draft is clean and the agent reads it back. After "atta 25 bag" it is 33,600 + 12,900 = 46,500, over the limit. A first line of 20 bags would already breach the limit (44,400) and skip the read-back. The catalog has two atta sizes (SKU-ATTA-10, SKU-ATTA-20), so always say the pack size ("das kilo"), or the agent has to ask which one.
Agent replies are generated, so never script them word for word. If the agent says something different, keep the take only if the facts are right.

## 4. Demo Day walkthrough (7 minutes)
1. 0:00-0:45 Problem and user (Ravi at a bazaar counter, back-office re-keying, wrong orders, credit breaches).
2. 0:45-3:15 Live golden path (as above). Narrate the trace while the agent talks.
3. 3:15-4:15 Glass box: open a past session in `/trace`, show the policy rule that fired and the human gate, show cost per order.
4. 4:15-5:15 Trust: read-back enforcement drill (say "confirm" before read-back: agent refuses), noisy replay result with measured accuracy, undo.
5. 5:15-6:15 Portability: switch to Delivery & COD pack, record one delivery with cash. Say: "same engine, same gateway, new pack file".
6. 6:15-7:00 Impact: unit economics (use measured cost per order, show the assumption table), roadmap (real Tally/Zoho adapter, more languages), ask.
Q&A prep: see section 5.

## 5. Likely questions and honest answers
| Question | Answer |
|---|---|
| Why not let Gemini write to the ERP directly? | Because models make mistakes and prompt injection exists. The engine validates, gates and audits. Gemini proposes. |
| How do you handle noise and misheard numbers? | Read-back always, per-slot confidence, targeted re-ask. Measured accuracy at 10 dB SNR is in the metrics table. |
| Is the ERP real? | DistroOS is a mock ERP behind an `ErpConnector` interface. A Tally/Zoho adapter is a roadmap item. Data is synthetic. |
| What does it cost? | Measured cost per order from the trace, plus the model in the idea deck. Say it as an estimate, not a result. |
| Languages? | Hinglish (code-switching) on the golden path. Add more by editing the pack lexicon and prompt fragment. |
| How is this on Gemini Enterprise? | The voice gateway runs on Cloud Run and uses the raw `google-genai` Live client. ADK powers the read-only Ops agent. Report the actual Gemini Enterprise registration status based on access after shortlisting (D-55, D-56, OQ-3). |
| What if the owner never answers? | Approval times out in 2 hours, reserve released, rep is told if the session is open and the owner gets an "expired" note. |

## 6. Pre-flight checklist (do 10 minutes before)
- [ ] Seed reset done, `/erp` shows stock atta 200, Parle-G 80, C-001 outstanding 33,600
- [ ] "hi" sent to WhatsApp test number from owner phone (and retailer phone)
- [ ] Verified owner's real Approve tap reaches the deployed webhook and resolves the rehearsal approval (D-35)
- [ ] Cloud Run instance warm (hit `/health`), `min-instances=1`
- [ ] Deployed Google Cloud URL visible in the recording frame
- [ ] Mic and playback levels set, no notifications
- [ ] `/trace` open on the new session id
- [ ] Phone charged, screen mirroring ready

## 7. Scripted run (measured from events and Firestore)
`scripts/golden_path.py` types lines 1-5 above into a session and checks, from the gateway's events: the first draft (C-001, 8 and 10 lines, total 5,760, no issues, read-back), the corrected draft (12,900, credit 46,500 vs 40,000, `CREDIT_LIMIT_EXCEEDED`, no read-back), the approval request and held order, the owner's decision, the time from the decision to the spoken read-back (target 3,000 ms), the confirmed order ID, the undone order, and per-turn latency. With `--project` it also reads stock and outstanding from Firestore after the commit (175/70, 46,500) and after the undo (back to 200/80, 33,600). A check that was not measured prints `"ok": null`. The exit code is 1 if any check failed.
```bash
read -rs DEMO_TOKEN; export DEMO_TOKEN
cd services/api
uv run python ../../scripts/golden_path.py https://<service-url> --owner whatsapp --reset --project <project id>
```
- `--owner whatsapp`: the engine sends one real WhatsApp message to the owner; tap Approve on the verified phone.
- `--owner erp`: the script approves through `POST /api/approvals/{id}/resolve` with the owner's own `OWNER_TOKEN` (`X-Owner-Token`, separate from the rep's `DEMO_TOKEN`; the endpoint is closed when `OWNER_TOKEN` is not set on the server); no tap needed (the engine still sends the WhatsApp message if `OWNER_WHATSAPP` is set on the server).
- `--reset` needs `ALLOW_SEED_RESET=true` on the server. Enable it only while rehearsing and remove it after: `gcloud run services update vaaniflow --update-env-vars=ALLOW_SEED_RESET=true` (and `--remove-env-vars=ALLOW_SEED_RESET`).
- Typed lines test the engine, the approval path and the read-back; they do not test the microphone, speech recognition or audio latency (D-22).
