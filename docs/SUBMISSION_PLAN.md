# Submission plan (6 Dec 2026, due 11:59 PM IST)

The entry needs six things: two short answers (prototype brief, build journey), three links (working
prototype, public GitHub repo, 1 to 2 minute video) and one PDF (the prototype deck).

| # | Item | Owner | State |
|---|---|---|---|
| 1 | Prototype link: `https://vaaniflow-495548908906.asia-south1.run.app/rep` (public session token in the page) | done | live, revision with D-100 and D-101, data reseeded |
| 2 | GitHub link (public) | Mukesh | repo reported public; merge PR #31 first so `main` is what judges read |
| 3 | Demo video, 1:50, one take of live speech plus an edit pass | Mukesh records, Claude edits | script below, rehearsed typed on the cloud app |
| 4 | Deck PDF from the Build 2036 prototype template (15 slides) | Claude drafts | needs real screenshots (below) |
| 5 | Prototype brief and build journey (text) | Claude drafts | section 5 |

## 1. Style direction for the video
Taken from `~/yt/research/explainer/DIRECTION.md`, adapted from game explainers to a product demo:

- **The product's own world, moving.** Only real captures of the live app: `/rep`, `/trace`, `/erp` and
  the owner's phone. No stock footage, no abstract shapes, no slide-like title cards held longer than 1.4 s.
- **The camera works on the real screen.** One recording, then punch-ins and pans (crop transforms) onto the
  exact thing being talked about: the draft card, the credit line in the trace, the WhatsApp buttons, the ERP row.
- **Every claim is performed.** "It checks credit" is the trace line appearing; "owner decides" is the real tap;
  "reversible" is the undo and the numbers returning. No number on a plain slide.
- **Captions, not narration.** Mukesh speaks only as Ravi, live. Short caption phrases (one idea at a time, the
  app's own typeface Hanken Grotesk), no sources or footnotes on screen; caveats go in the description.
- **Sound.** The real WhatsApp notification, a soft tick under trace events, one low bed ducked under speech.
  Loudness measured from the final MP4 (about -14 LUFS), raw numbers reported.
- **Cut on motion**, one hero per frame, nothing sits still more than 1 s except the final result.

## 2. Story (what the viewer believes at each beat)
| Time | Picture (real capture) | Ravi says | Caption | The viewer now believes |
|---|---|---|---|---|
| 0:00-0:10 | `/rep` on a phone-sized frame; draft card fills as he speaks | "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do." | "Say it. It's an order." | One Hinglish sentence is enough; shop and items are right (Rs 5,760) |
| 0:10-0:22 | Agent reads back; Ravi cuts in; draft changes to 25 bags | "Nahi, atta 25 bag." | "Interrupt it. It listens." | It handles corrections mid-sentence (Rs 12,900) |
| 0:22-0:38 | Punch into `/trace`: checks run, credit line 46,500 vs 40,000 | "Haan, maang lo." (to the approval offer) | "Gemini proposes. The engine checks." | The model does not decide; rules do |
| 0:38-0:54 | Owner's phone: WhatsApp message, thumb taps Approve | (silent) | "A human decides where it matters." | A real person approves on a real phone |
| 0:54-1:10 | Agent speaks unprompted; `/erp` row appears; stock 175 and 70, outstanding 46,500 | (silent) | "Booked after the tap. Re-read from the record." | The record is written by the engine, after approval |
| 1:10-1:24 | Ravi undoes; order shows undone; numbers return | "Wapas karo." | "Undo is a real entry. Nothing is deleted." | Everything is audited and reversible |
| 1:24-1:40 | Ravi asks for something the catalog lacks ("chana dal") and for an unclear atta | "Chana dal 5 kilo." / "Atta do bag." | "Unsure? It asks. It never guesses." | Wrong orders are refused, not committed |
| 1:40-1:52 | Pack switch, URL, repo, `#BuildwithGemini` | (silent) | "Same engine, new Action Pack." | It ports to other workflows |

Lines to say (keep natural, pause for the agent): section 3 of `docs/DEMO_SCRIPT.md` plus the two in the 1:24 row.
The first three lines and "Wapas karo" are the scripted golden path. Replies are generated, so keep a take only
when the facts on screen are right.

## 3. Rehearsal log (typed, on the cloud URL, revision 00026)
- `scripts/golden_path.py --owner erp --project gen-lang-client-0871814180`: every check passed (draft 5,760, credit 46,500 vs
  40,000, approval AP-0007, order A-1042, stock 175 and 70, undo restores 200 and 80 and outstanding 33,600).
  The run sent the owner's WhatsApp messages (approval request, receipt, retailer confirmation, undo notices).
- Typed runs do not test the microphone or speech recognition. The first real-voice rehearsal is Mukesh's.
- A-1042 is now an undone test order and AP-0007 is resolved. **Reseed before the take**, otherwise the next order
  is numbered A-1043 and the duplicate rule (30 minutes, same shop) can fire.

## 4. Mukesh's recording checklist (about 45 minutes)
1. Tell Claude to reseed. Confirm `/erp` shows atta 200, Parle-G 80, Sharma outstanding 33,600.
2. Owner phone: send "hi" to the WhatsApp test number first (24 h window). Screen-record the phone for the approval.
3. Screen layout 1920x1080: left `/rep` phone frame, right top `/erp`, right bottom `/trace` (one OBS scene, or three windows).
4. Record in one pass with the headset mic, quiet room. Save the raw screen file, the raw phone file, and note the clock time of the tap.
5. Send Claude the file paths. Claude cuts, adds punch-ins, captions, sound and renders in `~/yt/motion` (Remotion), measures loudness.
6. Upload the final to YouTube as unlisted or public yourself (Claude never publishes) and paste the link in the form.

Screenshots needed from the owner phone (real ones only): the approval request with the Approve and Reject buttons;
the receipt after approval; the retailer confirmation; the undo notice. Black out phone numbers before they go into the deck.

## 5. Short answers (draft)
**Prototype brief.** VaaniFlow lets a field sales rep speak an order in Hinglish or Tanglish and have it booked as an
audited transaction. Gemini Live understands the speech and proposes tool calls; our engine, not the model, validates
stock, price, credit and duplicates, asks the rep to confirm, asks the owner on WhatsApp when a rule is breached,
commits idempotently and re-reads the record before the agent says it is done. It helps FMCG distributor reps and the
owners who today re-key scribbled orders and chase wrong SKUs and credit breaches after dispatch. The same engine runs
other workflows through swappable YAML Action Packs.

**Build journey.** We started from one rule: Gemini never writes to a system of record. That shaped everything: typed tool
contracts, a policy engine with risk tiers, approvals through WhatsApp, undo as reversal entries. The hardest lessons were
about trust at the edges: product names heard in noisy speech (we moved from keyword matching toward letting the model
pick the product and the engine verify it), a visitor who could have undone someone else's order (fixed by refusing reused
session ids), and tool errors that must never be reported as success. Every change has a recorded decision (D-1 to D-101).

## 6. Deck (Build 2036 prototype template, 15 slides)
Source: the idea deck text in `~/Downloads/Context_Overflow_Idea_Submission.pptx`, updated to what is built.
Slide 6 (wireframes) is replaced by real screenshots; slide 10 holds the live captures; slide 11 holds only measured
numbers (see below); slide 12 carries the reviewers' feedback as the roadmap (noisy-market validation of phonetic SKU
matching, live Tally or Zoho endpoint, zero-wrong-customer commit rate in a pilot); slide 13 the three links.

Measured so far (cite the source in the notes, nothing else on the slide): first audio 614 ms median from speech end
(D-22, real mic); 1,330 ms from last voiced chunk; full test suite 1,108 passing; scripted golden path 12 checks passing
on the deployed service; engine decision time per turn under 110 ms in the trace above.
Not measured, so not claimed: line-item accuracy in noise, automation rate, cost per order (the idea deck's Rs 5 is a model).

## 7. Order of work
1. Now (Claude): reseed on request, capture `/rep`, `/trace`, `/erp` screenshots, build the deck PDF, write the briefs,
   merge-ready `main` (README check, secret scan).
2. Mukesh: voice rehearsal on the cloud URL, then the recording, then WhatsApp screenshots.
3. Claude: edit and render the video, loudness check.
4. Mukesh: upload the video, fill the form, submit before 11:59 PM IST.
5. After submission: turn `LOG_CONVERSATION` off, rotate `PUBLIC_SESSION_TOKEN`, set `--min=0`.
