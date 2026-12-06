# Recording script (one take, about 2 minutes of live action)

Cut to 1:50 afterwards. Agent replies are generated, so do not memorise them. Keep the take if the facts on screen match the "Expect" column.

## Before you press record (2 minutes)
1. Claude has reseeded. `/erp` shows Sharma General Store outstanding Rs 33,600, atta 200, Parle-G 80.
2. Owner phone: WhatsApp open on the VaaniFlow chat, screen recording on, volume up, notifications for other apps off. Send "hi" to the number if the last message from you is older than a day.
3. Laptop: three windows or one OBS scene at 1920x1080: `/rep` on the left, `/erp` top right, `/trace` bottom right. Open `/rep` on the cloud URL and leave it on "Start voice session".
4. Headset mic, quiet room, laptop speaker volume low (the agent's voice must not leak into the mic).
5. Start the screen recording and the phone recording. Clap once so the two can be lined up.

## The take
| # | You do | You say (Hinglish, natural pace) | Expect on screen |
|---|---|---|---|
| 1 | Click Start voice session | "Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do." | Draft: Sharma General Store, 8 bag Atta 10 kg, 10 case Parle-G, Rs 5,760. Agent reads it back and asks to confirm. |
| 2 | Cut in while it reads back | "Nahi, atta 25 bag." | Draft changes to 25 bag, Rs 12,900. Credit Rs 46,500 over Rs 40,000. Agent says owner approval is needed and offers to ask. |
| 3 | | "Haan, maang lo." | Trace: approval requested. Your phone buzzes with Approve and Reject. |
| 4 | On the phone, tap Approve (show the tap) | (say nothing) | Agent speaks on its own: approval came, order A-1042 confirmed Rs 12,900. `/erp` row appears; atta 175, Parle-G 70, outstanding Rs 46,500. Owner and retailer WhatsApp messages arrive. |
| 5 | | "Wapas karo." | Order shows undone; atta 200, Parle-G 80, outstanding Rs 33,600. Undo message on the phone. |
| 6 | | "Sharma ji ke liye chana dal 5 kilo, 2 bag." | Agent says chana dal is not in the list (only toor dal) and asks again. No draft line. |
| 7 | | "Atta do bag." | Agent asks which atta: 5, 10 or 20 kg. It does not pick one. |
| 8 | Click End session | | Stop both recordings. |

## Extra lines: address, retailer and stock questions (read-only, change no data)
Tested typed on the live app (revision 00030) on 6 Dec; answers are generated, so the wording varies. Say them at the start
(before line 1) or after line 7. Each answer comes from the records, not from the model's memory.

| # | You say | Expect (the facts) |
|---|---|---|
| A | "Atta das kilo ka stock kitna hai?" | 200 bags (after an order is booked and before undo it is 175) |
| B | "Parle-G kitna bacha hai?" | 80 cases |
| C | "Toor dal ka stock batao." | 60 bags |
| D | "Verma Mart kahan hai?" | 9 SV Road, near the bus stop |
| E | "SV Road wale Sharma ji ka address kya hai?" | 14 SV Road, near Shiv Mandir |
| F | "SV Road pe kaun kaun baaki hai?" | Gupta Provision, Sharma General Store and Verma Mart |
| G | "Gupta Provision ka last order kya tha?" | 10 bags Atta 10 kg and 5 bags Toor dal 5 kg |
| H | "Sabse bada order kiska hai?" | Gupta Provision, Rs 24,000 |
| I | "Sharma ji ka outstanding kitna hai?" | Refused: it says it cannot share credit or balance. Good for the "it knows its limits" beat. |

A good beat: say "Sharma ji ka address kya hai?" without "SV Road wale". There are two Sharmas (General Store on SV Road, Kirana on
Station Road), so the agent asks which one instead of picking. Then answer "SV Road wale".
Do not ask for the address of a shop and then order in the same breath; let the agent finish each answer first.

Total spoken: five sentences plus "Haan, maang lo". If the agent talks over you, wait for it to finish before the next line.

## If something goes wrong
- Agent asks "owner approval" before you reach line 2: the duplicate rule fired. Tell Claude to reseed, restart the take.
- No WhatsApp buzz within 10 seconds: wait, then check `/erp` approvals. Do not tap anything twice.
- Agent misreads a number: say it again once. Keep the take only if the final order shows 25 bags and Rs 12,900.
- Session ends by itself after 10 minutes: that is the public time limit. Start a new one.
- After a bad take, tell Claude "reseed" and go again. Every take needs a fresh reseed.

## What goes in the edit (Claude does this)
Punch-ins: draft card at line 1 and 2, the credit line, the phone tap, the `/erp` row and numbers, the undo numbers, the two refusals. Captions from `docs/SUBMISSION_PLAN.md` section 2. End card: URL, repo, #BuildwithGemini.
