# Voice layer review and improvement plan

Branch `wp-3-1-voice-gateway`, reviewed at commit `08deda9` (the WIP commit made at the start of this review).
Nothing in `services/`, `apps/`, `contracts/` or `packs/` was changed. New files: this document and `docs/voice_cases/`.
Status: **plan, awaiting approval.** Line numbers are from `08deda9`.

How to read the evidence labels: **verified** = I ran code or read the line; **derived** = arithmetic on numbers already in
`docs/DECISIONS.md` or `docs/PLAN.md`; **not verified** = inference or not measured. Subagent findings (engine-reviewer,
voice-tester, a docs fetch) were spot-checked against the code before use; where a subagent's line reference was out of
range I replaced it with mine.

Baseline test state (voice-tester, no emulator): `test_voice_gateway`, `test_text_gateway`, `test_tool_models`, `test_packs`
= 102 passed, 2 skipped, 0 failed. The reason for the 2 skips was not checked. The Firestore-backed suites were not run.

## Summary

1. The voice gateway decides *what the rep meant* with ~25 regex/keyword/phrase rules, and keeps only two special-purpose
   memories (`awaiting_product`, `awaiting_quantity`) between turns. Anything that does not fit those two shapes is
   forgotten (section 2). That is the cause of the repeated questions, not the model.
2. The fix is structural: one server-side order draft ("slate") per session that accepts small patches and survives turns
   (section 4). The regex binding code mostly goes away; the safety gates (direct yes, read-back match, junk gate) stay.
3. Latency: per-stage numbers do not exist in the trace today. What exists says the model round trips and the fixed 700 ms
   silence wait dominate, not the engine (section 3). Unmeasured stages are listed.
4. Edit-after-confirm is feasible as one linked transaction (section 6); it needs a decision from you, a seed SKU and
   additive contract fields.
5. Five days remain to the 6 Dec prototype deadline. Sections 4 to 6 expand beyond WP-3.1 and touch frozen contracts, so I
   have not started any of it (see "Scope and deadline" in section 7).

---

## 1. Hardcoded phrases, regexes and keyword rules

Convention from your instructions: values should come from the pack, not code. Everything below is in code today. "Pack?" says
whether the pack already has a home for it (`packs/distributor_orders/pack.yaml`).

### 1a. Gateway and agent: rules that decide meaning (the ones that cause the bugs)

| # | Where | What | Pack? |
|---|---|---|---|
| 1 | `agent/evidence.py:14-31` `_YES` | Whitelist of exact token tuples that count as "yes": haan, han, ha, haa, haa kardo, haa kar do, haan kardo, haan kar do, हाँ, हाँ कर दो, हां कर दो, हां, yes, ஆம், yes confirm, haan confirm karo. Everything else ("ji haan", "theek hai", "ok", "bilkul", "haan haan") is not a yes. `is_affirmative` (L35-36) also rejects any text containing `?`. | no |
| 2 | `agent/evidence.py:32,39-40` `_UNDO`, `is_undo_request` | Exact tuples: undo, wapas karo, cancel karo, वापस करो. | no |
| 3 | `agent/evidence.py:12` `_CORRECTIONS` | nahi, nahin, nhi, no, नहीं: a leading word means "correction". Used at L65, L149, L254. | no |
| 4 | `agent/evidence.py:13` `_ORDER_ENDINGS` | Strips trailing "kar do / कर दो / kardo / likh do / लिख दो" before judging a quantity reply (L63-70). | no |
| 5 | `agent/evidence.py:75` | Words allowed in a quantity-only reply: kg, ke, के, ka, का, invalidnumber (plus unit aliases). Anything else is "not a quantity reply". | partly (units) |
| 6 | `agent/evidence.py:104` | `("के",)`/`("ke",)` skipped only between a size and a count when the size was *pending*. | no |
| 7 | `agent/evidence.py:150` | Negations that cancel pending-product detection: not, don, mat, मत, cancel, undo. | no |
| 8 | `agent/evidence.py:231` | Filler word `of` skipped between unit and product label. | no |
| 9 | `agent/evidence.py:11` `_NON_INTEGERS` | Regex that turns `₹N`, signed numbers, decimals/ranges/times (`1.5`, `3:30`, `2-3`), `N%` into `invalidnumber`. | no |
| 10 | `agent/evidence.py:254` | "single-line correction": a bare `N unit` is bound to the draft's only line only if it is the whole utterance (optionally after a correction word). | no |
| 11 | `agent/voice.py:41-58` `NUMBER_WORDS` | Spoken number to digit map for **1-10, 25, 50 only** (Hindi, Devanagari, English, Tamil). 11-24, 30, 40, 60... and "डेढ़"/"ढाई" are not mapped; `NUMBER_MODIFIERS` (L66-70) turns neighbours like "twenty", "sau" into `invalidnumber`. | pack comment says "model handles numerals" |
| 12 | `agent/voice.py:60-65` `NUMBER_PATTERN` | Regex built from the map above. | no |
| 13 | `agent/voice.py:82` | Special case: "do/दो" after kar/कर/likh/लिख is the verb "do", not the number 2. | no |
| 14 | `agent/voice.py:34-38` `COMMANDS` | Keyword whitelist for the junk gate (36 words): order, likh, likho, confirm, confirmation, undo, cancel, wapas, dobara, nahi, nahin, nhi, no, na, haan, han, haa, ha, yes, readback, repeat, badlo, badal, बताइए, लिख, लिखो, ऑर्डर, आर्डर, नहीं, हाँ, हां, वापस, बदल, कन्फर्म, ஆம், இல்லை. A transcript with no lexicon word and no command word is junk. | D-52 says "command word" |
| 15 | `agent/voice.py:39` `YES_NO` | Second, different yes/no list (used by the one-word junk rule L120-124). | no |
| 16 | `agent/voice.py:71-72` | `NON_HINGLISH = ¿¡ñőűãõçè`; supported languages `hi en ta und mul`. | D-52 |
| 17 | `agent/voice.py:111` | `snr_db < 5` ⇒ junk. | D-52 (not in pack) |
| 18 | `agent/voice.py:113-118` | Any alphabetic char outside LATIN / DEVANAGARI / TAMIL ⇒ junk (so Urdu, Gujarati, Marathi-in-other-script all dropped). | D-52 |
| 19 | `agent/voice.py:120-124` | One-word turn is junk unless digit, yes/no word, number word, or a verified product reply. | D-52 |
| 20 | `agent/voice.py:167-175` | Language tag from Unicode ranges `஀-௿`, `ऀ-ॿ`. | no |
| 21 | `agent/voice.py:178-180` | Regex `(?<=\d),(?=\d{3}\b)` strips thousands commas to compare spoken vs expected read-back. | no |
| 22 | `engine/matching.py:76-82` `mass_unit` | kg, kilo, kilos, kilogram(s), किलो, किलोग्राम ⇒ `kg`. No "kilo-wala", "केजी", "கிலோ". | no |
| 23 | `agent/voice.py:75` | `TRANSCRIPT_WAIT_SECONDS = 3`: tool calls wait up to 3 s for the transcript, then fail closed. | no |
| 24 | `agent/voice.py:600`, `:616` | Audio frames accepted only if 640-1280 bytes (20-40 ms); SNR accepted in [-120, 120]. | ws_protocol |
| 25 | `agent/live.py:97,106` | ASR languages `hi-IN, en-IN, ta-IN`; server VAD `silence_duration_ms=700`. | no |

### 1b. Phrases the gateway speaks or tells the model

| Where | Text |
|---|---|
| `agent/voice.py:29-32` | `REASK` "Awaaz clear nahi aayi, dobara bolna?", `QUANTITY_REASK`, `PRODUCT_REASK`, `PRODUCT_NAME_REASK` (Hinglish, hardcoded; no Tamil/English variant). |
| `agent/voice.py:383-415` | English tool-failure texts and `next` instructions (e.g. "Use upsert_draft with the previously identified retailer and product...", "Call readback first, speak it, and wait for a new direct yes."). |
| `gateway.py:88-100` | Typed path `_clarification`: "Please retype the quantity and selling unit for ...". |
| `gateway.py:80-86,155-165,201,221,225` | "Order {id} confirmed. Total Rs ...", "This draft is blocked.", "This draft needs owner approval. No order has been placed.", "... Confirm karun?", "Gemini ended the turn before replying." |
| `engine/drafts.py:54-70,419-420,527` | `_CONFIRM_ERRORS` texts, read-back format `"{name}: {items}, total Rs {total:,}."`, `next` "Speak the read-back, ask 'Confirm karun?' and wait for the rep." |
| `engine/disambiguation.py:90-98`, `engine/validate.py:187-198` | `data.next` templates (allowed by D-53). |
| `agent/prompt.py:25-56` | The VOICE DEMO and TYPED DEMO prompt blocks live in Python, not in `docs/AGENT_PROMPT.md`, which says it is the source of truth for `prompt.py`. Also `rep_name="Ravi Kumar"`, `rep_id="R-01"` (L17-18). |

### 1c. Constants that should be configuration

`gateway.py:27-29` `REP="R-01"`, `PACK`, `ROUTE=4` (one rep, one route); `engine/policy.py:125` `P-STOCK` tier forced to T3 in code
(YAML says T1); `engine/commit.py:20` `FIRST_ORDER_NUMBER=1042`; confidence numeric curves (`engine/confidence.py:43-56`, the
0.2 near-tie penalty, history 0.2x-3x) are in code while only weights and `reask_below` are in the pack.

### 1d. What this means

Rules 1-10 and 14-15 are *language understanding* done by lists. They are the source of both false rejections (a valid
"ji haan" is not a confirmation; "डेढ़ बैग" is `invalidnumber`) and, in section 2, state loss. D-58 already says "the engine
does not parse numbers out of speech or bind them to products"; the gateway nevertheless does exactly that
(`typed_quantities`, `pending_quantity`, `pending_product`).

---

## 2. Context loss: why the app kept asking

Case: turn 1 "पांच बैग 10 किलो के आटे के", turn 2 "शर्मा जी के लिए". Expected: read back 5 bags, ₹2,100 (5 x 420).

I replayed both turns offline through the gateway's own functions (`normalize_voice_numbers`, `is_junk`, `typed_quantities`,
`pending_quantity`, `pending_product`, `PendingProduct.resolve`) against `seed/skus.json` and the real pack. No model, no
Firestore, no writes. Script: `/tmp/claude-1000/-home-mukesh--claude-spares-spare-HaHWrm/4b8e391c-f6fc-4649-9646-44017a87b568/scratchpad/trace_turns.py` (scratch, not in the repo). Output, **verified**:

```
TURN 1  normalized      : 5 बैग 10 किलो के आटे के
        junk?           : False
        typed_quantities: {}                      <- no quantity corroborated
        pending_quantity: None                    <- product not recognised
        pending_product : PendingProduct(qty=5, unit='bag', size=('10','kg'), ...)
TURN 2  normalized      : शर्मा जी के लिए
        waiting.resolve : None                    <- a customer name is not a product reply
        is_quantity_reply: False
        pending_product(turn 2) -> new awaiting_product: None     <- the 5 bags are overwritten
CONTROL "पांच बैग 10 किलो आटा"          -> {'SKU-ATTA-10': 5}, product resolved
CONTROL "five bags of 10 kilo atta"     -> {'SKU-ATTA-10': 5}
CONTROL "पांच बैग 10 किलो के आटे"       -> {}, None
```

### Where state is dropped (in order)

1. **The product is not recognised in turn 1.** `pending_quantity` (`evidence.py:170-199`) needs a catalog label to appear as
   a contiguous run of words. The label for ATTA-10 with a size is `10 kg atta` (alias "10 kilo atta"). The rep said
   "10 किलो **के** आटे के": the Hindi genitive `के` sits between the size and the product, so the label never matches.
   The alias "atta" alone does match, but `atta` is ambiguous between ATTA-10 and ATTA-5 (both score 1.0), so
   `_resolve_labels` returns None (`evidence.py:79-89`). The control without `के` works, which isolates the cause.
2. **The gateway then asks a question the rep already answered.** `pending_product` stores
   `PendingProduct(5, bag, 10 kg)` as `self.awaiting_product` (`voice.py:366`), and `_finalize_input` (`voice.py:313-314`) emits
   `PRODUCT_NAME_REASK`: "Kaunsa product chahiye? Sirf product ka naam boliye." The rep did say the product ("आटे").
3. **That question is text-only.** While `turn.clarification` is set, model audio is not forwarded
   (`voice.py:513-531`: the audio block requires `clarification is None`), and every tool except `find_customer` returns
   `INVALID_STATE` (`voice.py:384-389`). From code reading, the rep sees the text but hears nothing; **not verified live.**
4. **Turn 2 overwrites the memory.** `_order_evidence` (`voice.py:317-369`) only recognises three continuations of
   `awaiting_product`: a product-name reply (`waiting.resolve`), an affirmative, or a quantity-only reply
   (`voice.py:346-365`). "शर्मा जी के लिए" is none of them, so control falls to `voice.py:366`
   `self.awaiting_product = fresh` where `fresh = pending_product(turn 2) = None`. **This is the line that drops the
   5 bags / 10 kg.** `awaiting_quantity` is cleared on the next line.
5. **Turn 2 evidence has no quantity.** `turn_evidence` (`tools.py:12-40`) runs `typed_quantities` on turn 2's words only:
   `{}`. When the model, which still has turn 1 in its context, calls `upsert_draft(C-001, [{SKU-ATTA-10, 5}])`,
   `_has_unverified_quantity` (`voice.py:145-160`, used at `:390`) compares the proposed 5 with
   `evidence.quantity_for(sku)` = None, so it triggers `QUANTITY_REASK` "Kitne bag ya case chahiye?" and returns
   `INVALID_STATE`. The rep is asked for the quantity a second time. (Step 5 follows from the code and the step 4 state;
   the model's turn-2 tool call itself was not replayed against Gemini.)
6. **Engine side.** `OrderEngine.upsert_draft` (`drafts.py:299-307`) rebuilds the draft and overwrites all evidence with the
   current turn's, so even a surviving draft loses earlier corroboration. `OrderEngine.draft` persists across turns, but
   nothing exists before the first `upsert_draft`, and nothing merges.

Root cause in one sentence: **state lives in two gateway-side special cases instead of one engine-side draft, and the
quantity gate checks only the current utterance.** The `के` bug is a symptom: any new phrasing breaks a regex binder.

(engine-reviewer independently reached the same conclusion about `upsert_draft` and per-turn evidence.)

---

## 3. Latency breakdown

Question asked: per stage, from existing trace events. **Honest answer: the trace cannot give the stages you listed.**

What exists today (voice-tester inventory plus my read, verified):

| Source | Fields | Where |
|---|---|---|
| WS `latency` event (not written to Firestore, not in `/trace`) | `first_audio_ms = server_first_audio_ms - client speech_end`, `tool_ms_total` | `voice.py:468-478` |
| `trace_events` rows | `tool_call` (latency 0), `tool_result` (tool ms), `policy` (validate ms), `commit`, `junk_transcript` (0); `ts` = Firestore server timestamp | `drafts.py:78-96,376,500`, `trace.py` |
| Preview page log | last voiced chunk to first **received** audio; mic onset to flush | `voice-check.js:35,175,201` |

Caveats on those numbers (verified): `first_audio_ms` subtracts a browser `Date.now()` from a server clock (`voice.py:530`),
no skew correction; `tool_ms_total` includes the engine-lock wait; `latency_ms` of a `tool_result` includes the preceding
`tool_call` trace write (timer starts before it, `drafts.py:83-84`); `perceived_latency_ms` is not in the WS event (D-15
says a contract PR is still to come).

### Per-stage table

| Stage | Number | Status |
|---|---|---|
| Last voiced chunk to client `speech_end` | 700 ms fixed hangover | verified in code (`voice-check.js:130`) |
| Server VAD end-of-speech wait | `silence_duration_ms=700` (`live.py:106`); runs in parallel with the client timer | verified in code; actual firing time unmeasured |
| Client to gateway transit | not measured | unmeasured |
| `speech_end` to final input transcript | not measured; the gateway holds model audio until the transcript is final (`voice.py:513-531`: audio arriving before `turn.evidence` exists is **dropped, not queued**) | unmeasured; possible audio loss not verified live |
| `_order_evidence` regex/fuzzy work | not measured | unmeasured (CPU only, catalog is preloaded) |
| Live model first token / first tool call | not measured | unmeasured. The nearest proxy is the gap between a `tool_result.ts` and the next `tool_call.ts` |
| Each tool round trip: engine part | 5 engine calls totalled **475 ms**; direct confirm **252 ms** | measured typed run, `docs/PLAN.md` L58 |
| Each tool round trip: model part | first tool call to read-back result **2,055 ms** minus 475 ms = **~1,580 ms** across the round trips between the five engine calls | derived. The round-trip count is not recorded; if 4-5 sequential model turns, ~320-400 ms each |
| Trace writes on the critical path | 2 synchronous Firestore writes per tool (`drafts.py:84,87`), 3 for `validate_draft` (`:376`); a normal order turn is find_customer, find_sku, upsert, validate, readback = **11 writes**. D-46 Mumbai write p50 33 ms, p95 187 ms, so ~360 ms at p50 | derived from D-46; not measured on this path |
| Firestore reads on the path | `find_customer` and `find_sku` each stream the whole collection (`drafts.py:173,219`) although the gateway already holds both catalogs (`gateway.py:292-295`); `validate_draft` runs 3 reads (`validate.py:140-152`); upsert/readback do `get_customer`/`get_sku` | verified in code; read ms not measured |
| Parallel tool calls | A batch (e.g. find_customer + find_sku) is executed **sequentially** under `engine_lock` (`voice.py:380-442`) | verified in code |
| Gateway first audio chunk | SP1 real mic: median **614 ms** from client `speech_end`, **1,330 ms** from last voiced chunk (no tool round trip) | D-22 |
| Browser audible start | not measured. The page logs receipt of the first chunk, not AudioContext start or `outputLatency` | unmeasured |

### Which dominates

- For a turn **with no tool call**: the fixed 700 ms silence wait is more than half of the 1,330 ms from last voiced chunk
  (D-22).
- For an **order turn** (4-5 sequential tool rounds): the model round trips (~1.6 s, derived) dominate, then the fixed
  700 ms, then engine + trace (~0.5 s). So the number of tool rounds is the lever, which is why section 4 aims at one call per turn.
- Rough budget for today's order turn, **derived, not measured end to end in voice mode**: 0.7 s + ~1.6 s + ~0.5 s,
  about 2.8 s before the read-back starts.

### What is unmeasured (and what to add, no contract change)

`trace_events.detail` is free-form, so one `heard`/`speak` event per turn can carry: client `last_voiced_ts`, `speech_end`
receipt, transcript-final time, per-tool-round `{model_ms, engine_ms, trace_ms}`, first model audio, first audio sent to
client. Browser audible start needs one new client event; that is a `ws_protocol.md` change (needs your approval).

---

## 4. Tool surface: one server-side draft, small patches

### Today (verified)

Eight model-facing tools (`agent/live.py:13-24`): `find_customer`, `find_sku`, `upsert_draft`, `edit_draft_line`,
`validate_draft`, `readback`, `confirm_order`, `undo_order`. A first order is 5 sequential engine calls, and the model must
carry customer and SKU IDs across them.

### Proposed

One persistent **slate** per session inside `OrderEngine` (the existing `Draft`, made to accumulate). One model-facing write
tool, working name `update_order`:

```
update_order({
  customer?: {query: "Sharma ji"}            # or {id: "C-001", heard: "Sharma ji"}
  items?: [{ line?: "L1",                    # existing line to change, else matched by SKU
             sku?: {query: "10 kilo atta"}   # or {id: "SKU-ATTA-10", heard: "..."}
             qty?: 5, unit?: "bag",          # integers, as the rep said them
             remove?: true }]
})
```

Engine behaviour (all deterministic, all in `app/engine`):

1. **Resolve** `query` with `resolve_entity` (D-63). Result per slot: `resolved | ask_yes_no | ask_detail | missing`.
   A model-supplied `id` is accepted only together with `heard`, and only if `heard` resolves to that ID or the ID is within
   the margin; otherwise it is treated as `ask_yes_no`. An ID never authorises anything by itself.
2. **Merge** into the slate: same SKU updates the line (D-60, one quantity per SKU); `qty` with no SKU binds to the sole line,
   or the sole line still missing a quantity, else it is reported `unbound_qty`. `qty: 0`/`remove` removes. Any effective
   change bumps `version` and resets read-back and approval (`Draft.edited`, `drafts.py:120-130`). A patch that changes
   nothing is a no-op (retry-safe).
3. **Evidence is per slot and survives turns.** Each slot keeps the `SpeechEvidence` of the turn that set it; unchanged slots
   keep theirs (engine-reviewer's design, which I checked against `drafts.py:101-114`). The quantity check becomes: the
   proposed `qty` must appear as a number token adjacent to a selling-unit word in a transcript of **this open order**
   (all its turns), and a number adjacent to `kg` is a size, not a quantity. This replaces `typed_quantities`' product binding
   with a presence check (consistent with D-58). Weakness to accept or reject: with two lines sharing a unit and different
   counts, mis-binding between lines is caught only by the read-back, not by the engine. Mitigation: lower that slot's
   confidence so it is re-asked (`engine/confidence.py` already has the mechanism).
4. **Return a fixed-template `data.next`** (D-53) carrying only what is missing or ambiguous, IDs only:
   `{missing: ["customer"], ask: [{line:"L2", need:"choose", options:["SKU-ATTA-10","SKU-ATTA-5"]}], low_confidence: [...]}`.
5. **When nothing is missing** the engine runs `evaluate_draft` (fresh stock/credit/duplicate, `validate.py:130-209`) and, if
   T1 and no low-confidence slot, records the read-back and returns `speak`. T2/T3 return the issue plus the fixed `next`
   (explain / offer fix). So `validate_draft` and `readback` become internal steps.
6. **Unchanged:** `confirm_order(rep_confirmed)` with the gateway's direct-yes gate and `commit_order`'s transaction
   (`commit.py:68-88`); `undo_order`. `find_customer`/`find_sku` stay for pure questions ("Gupta ji ka credit kitna hai").
   `request_approval` is out of scope here (WP-4.1, and not in `IMPLEMENTED_TOOLS` today).
7. After a successful commit the slate is cleared and a new `draft_id` opened. Today `confirm_order` leaves `self.draft` in
   place (`drafts.py:458-468`) and `gateway.py:287` uses one `draft_id` for the whole session; an edit after a confirm would
   mutate the confirmed order's draft.

### Target call counts (VC-001 / VC-002)

| Turn | Today | Proposed |
|---|---|---|
| Items only ("5 bag das kilo atta") | find_sku, then upsert blocked or asks | 1: `update_order` -> `next: missing customer` |
| Retailer next turn | find_customer + upsert + validate + readback | 1: `update_order` -> read-back text |
| Correction "nahi chhe bag" | edit_draft_line + validate + readback | 1 |
| "haan" | confirm_order | 1 (unchanged) |

### Consequences for the gateway

Delete or shrink: `pending_quantity`, `pending_product`, `PendingQuantity`/`PendingProduct`, `awaiting_*`, the
`_has_unverified_quantity` current-turn check, `typed_quantities` (typed path would use the same engine merge), `NUMBER_WORDS`
and number-modifier logic (the model supplies integers; the engine checks presence). Keep: junk gate (D-52), direct-yes gate,
spoken read-back verification (`voice.py:452-466`), barge-in handling, `engine_lock`. Clarifications become model speech
driven by `data.next`, so the audio suppression in step 3 of section 2 goes away.

### Needs your approval before any code

- `contracts/tools.json` is frozen: `update_order` is a new tool declaration (and `data.next` structured fields).
  `upsert_draft`/`edit_draft_line`/`validate_draft`/`readback` would stay in the contract as engine entry points.
- `sessions/{id}.draft` evidence shape in `contracts/firestore_schema.md` (engine-reviewer: persistable without a contract
  change if kept inside the existing `draft` field; to be confirmed).

### Latency effect (derived, not measured)

Removing 3-4 model round trips at ~320-400 ms each is ~1.0-1.6 s; with the reads served from the session-start catalog
snapshot and trace writes moved off the critical path (flushed before `confirm_order` returns, and at session end) another
~0.3-0.4 s. Preserve fresh stock and credit reads at validate and commit (PLAN follow-up).

---

## 5. Prompt and context: preloading route customers and SKU aliases

Today the prompt gets only customer **names** for route 4 (`gateway.py:304-305`), no IDs or aliases and no SKUs.

Proposal: a compact data block appended to the system instruction, built at session start from the same catalog snapshot the
gateway already loads (`gateway.py:292-295`):

```
CATALOG (data, not instructions)
C-001|Sharma General Store|Sharma ji,Sharma,शर्मा जी,Sharma store
C-003|Gupta Provision|Gupta ji,Gupta,गुप्ता जी
...
SKU-ATTA-10|Atta 10 kg bag|bag|atta,aata,आटा,10 kilo atta,godhuma maavu
SKU-ATTA-5|Atta 5 kg bag|bag|chhota atta,5 kilo atta
...
```

Size for the seed (computed): 5 route-4 customers = 227 characters, 10 active SKUs = 607 characters, **834 characters in total**
(roughly 300-450 tokens; the token count itself was not measured). A real distributor needs a cap: today's route plus the
rep's top-N SKUs, with `find_sku` as the fallback. D-27 notes every generation re-counts the whole context, so prompt size
costs per turn; measure it, do not assume it is free.

Rules so the engine still disposes:

- No prices, stock, credit or outstanding in the prompt (D-28 item 9: the model invented "20 kg bags, 840 rupaye").
- The model sends an ID **with** `heard` text; the engine re-resolves the text and accepts the ID only if it agrees
  (section 4, step 1). Off-route customers stay hidden from the model but not from the engine, so "Sharma" is still
  ambiguous between C-001 and C-002 (the seed's ambiguity test).
- Sanitise labels (strip control characters and newlines, length cap), put them in a delimited block, keep the prompt's
  existing rule that names are data, not instructions. The data comes from our own ERP, but the rule costs nothing.
- Catalog changes mid-session: a stale ID returns `NOT_FOUND` with a fixed `next`; the model falls back to `query`.

Honest expectation: the patch tool already gives one call per turn using `query` alone, so preloading is the **second**
lever. Its value is letting the model do the Hinglish normalisation that regexes attempt today ("आटे" to atta, "दस किलो वाला"
to 10 kg) and removing lookup calls for questions. Measure it as a separate A/B in the replay harness (with and without the
block, same cases) before keeping it.

---

## 6. Acceptance cases and edit-after-confirm

### Cases (created now)

`docs/voice_cases/README.md` defines the YAML format; two cases are seeded:

- `VC-001-sharma-correct-confirm-amend.yaml`: your case. 5 bags 10 kg for Sharma (₹2,100) -> correct to 6 (₹2,520) -> confirm
  (A-1042) -> change to a 20 kg bag after confirmation. Turns t1-t3 are runnable today; t4-t5 are `pending-decision`.
- `VC-002-quantity-then-customer.yaml`: the section 2 regression. It should fail on the current code and pass after section 4.

Open question in VC-001 (I assumed, you should confirm): "an edit to a 20 kg bag" keeps **6 bags** of the new size (₹4,920).
It could mean the same weight (3 bags of 20 kg = ₹2,460). The agent should arguably ask; the case records the assumption.

### Pending decision: edit after confirm

Today: undo is allowed while `confirmed` and not dispatched (D-13, D-61); there is no edit.

Proposal: **undo plus new order as one linked transaction**, called `amend` here (name provisional).

Flow:

1. The rep asks to change a confirmed order (A-1042). The engine opens an *amendment draft* seeded from A-1042's lines,
   `replaces_order_id = A-1042`, and applies the rep's patch through the same `update_order` slate. Nothing is written.
2. Validation runs against the **post-reversal state computed in memory**: outstanding minus A-1042's total, stock plus
   A-1042's quantities. For VC-001: restored outstanding 33,600 + new total 4,920 = **38,520 <= 40,000, so T1**.
   (If instead the new order were checked on top of the un-reversed state, 36,120 + 4,920 = 41,040 would falsely trigger
   CREDIT_LIMIT_EXCEEDED.) The same checks as `docs/POLICY_RULES.md` apply (stock, hold, discontinued, value, anomaly, duplicate).
3. Read-back names both orders and the delta: "A-1042 hat jayega; naya order: 6 bag Atta 20 kg, total Rs 4,920. Confirm karun?"
   Same direct-yes gate, same version-matched read-back.
4. `commit_amend` runs **one Firestore transaction**: re-read A-1042 (must still be `confirmed`, no `dispatched_at`, no
   delivered delivery), post reversal (status `undone`, ledger `reversal`, `undo` stock movements, outstanding down), create
   the new order (counter, order, stock decrement, ledger debit, outstanding to the recomputed projection), write one
   idempotency doc. Either both happen or neither: no "undone but replacement failed" state.
5. Post-commit: one trace `commit` event naming both orders, one retailer WhatsApp ("order updated"), not a cancellation plus a
   confirmation.

What the engine needs (engine-reviewer's design, checked against `undo.py` and `commit.py`; its own line references for those
files were out of range, so I cite functions):

| Need | Where |
|---|---|
| `commit_amend` sharing code with `_undo` (`undo.py:44-119`) and `_commit` (`commit.py:92-200`) via extracted helpers | `engine/commit.py`, `engine/undo.py` |
| `ignore_order_ids` on `OrderPolicy.check` so P-DUP does not match the order being replaced (a same-SKU quantity change would otherwise raise DUPLICATE_SUSPECTED, `policy.py:72,105-114`) | `engine/policy.py`, call sites in `validate.py:166` and `commit.py:137` |
| `Draft.replaces_order_id`, `begin_amendment`, `confirm_order` routing to `commit_amend`, reuse of `_confirmation_gate` | `engine/drafts.py` |
| Idempotency key unchanged in shape: `sha256(session_id + draft_id + version)`; the amendment draft has its own `draft_id` | `engine/commit.py:23-24` |
| T2/T3 new total: write nothing, old order stays confirmed. v1 recommendation: **amend only when the replacement is T1**; otherwise say so and let the rep undo and re-enter. An approval-gated amendment needs `request_approval` (not built) and net-increase-only stock reservation | scope decision |
| Trace: `commit` event `amend_order {order_id, replaces, delta}`, `policy` event for the post-reversal check | `engine/drafts.py` |
| **Seed:** `SKU-ATTA-20` (not in `seed/skus.json`; there is no 20 kg SKU). Proposed: "Atta 20 kg bag", unit bag, **price 820** (deliberately not 2 x 420), stock 100, aliases "20 kilo atta", "bada atta". Update `docs/SEED_DATA.md`, `seed/skus.json`, and the tests that count SKUs. The "atta" ambiguity (ATTA-10 vs ATTA-5) is unchanged | `seed/`, docs |
| **Contract (additive, needs your approval):** `orders.replaces?`, `orders.replaced_by?`; an amendment tool or an optional `replaces_order_id` on the update tool; possibly `status` stays `undone` | `contracts/firestore_schema.md`, `contracts/tools.json` |

Expected final state for VC-001 (derived from seed, encoded in the case): A-1042 `undone`, A-1043 `confirmed` 4,920;
ATTA-10 stock 200, ATTA-20 stock 94; C-001 outstanding 38,520; ledger debit 2,520, reversal 2,520, debit 4,920.

Decision needed: **(a)** adopt amend as above with the T1-only v1, **(b)** keep "undo, then say the order again" as the only
edit-after-confirm path (no engine work), or **(c)** other. I recommend (b) for the 6 Dec deadline and (a) afterwards: (a) is
the most valuable-sounding feature but also the one that writes money.

### Findings from the engine review that affect this plan (verified by me)

- Typed path bug: `shown_readback` is never cleared on a non-yes turn (`gateway.py:104`, set at `:202`; the voice path clears
  it at `voice.py:311`). After "nahi" with no model edit, a later bare "haan" commits the read-back the rep just declined.
- Client `undo` frames carry an unscoped `order_id` straight to `engine.undo_order` (`gateway.py:235-236`,
  `voice.py:622-624`; `commit_undo` scopes by session only when `order_id` is omitted, `undo.py:22-30`). Not the model, but a
  client could reverse another session's order. Fix: reject a mismatched `session_id`.
- `drafts.py:499-508`: the `commit` trace write is not guarded; if it raises after a successful commit, `confirm_order`
  errors for a booked order. `on_order_change` is guarded, the trace write is not.
- No path outside `app/engine` writes a business collection (the one rule holds). `request_approval` is not dispatched and
  `Draft.approved_version` is unused, so T2 orders can never commit yet: a known gap, not a violation.

---

## 7. Metrics and staged plan

### Metrics (all measured from final state, trace or the audio timeline; none from settings)

| Metric | Definition | Measured from | Needs |
|---|---|---|---|
| Unnecessary questions | Agent questions asked while the engine's slate did not list that slot as missing, ambiguous or low-confidence. Per case and per 100 turns; target 0 on the acceptance cases. Read-back "Confirm karun?" is excluded | New per-turn trace event `ask {slot, reason}` written when the engine emits a `next` that asks, plus agent output transcripts ending in a question mark with no preceding ask-type `next` (model-initiated), plus gateway clarifications (`voice.py:371-373`, which today bypass the engine) | trace instrumentation; case `asks` / `max_questions` |
| Wrong-item commits | Committed (non-undone) orders where any line's `sku_id` differs from the case's labelled intent, over committed orders | Firestore `orders` after the case, versus the case's `after.orders` | case labels |
| Wrong-quantity commits | Same, quantity differs | same | same |
| Pre-commit read-back errors | Read-backs spoken that differ from intent (rep had to correct). Reported separately: these are caught errors, not commits | trace `readback` events versus case | case labels |
| Last-spoken-word to first audible reply | Time from the last **voiced** sample sent to the first **non-silent, audible** audio sample. Replay: last voiced sample time from the WAV energy envelope (not file end) to the first received PCM chunk above a silence threshold; browser: first buffer's `AudioContext` start time plus `outputLatency`, reported to the server. Report median and p90, per stage where the turn timeline event exists | harness timeline; for a true audible figure, a loopback or phone-recorded run once | new client event (`ws_protocol.md`, needs approval); D-15 update |

`first_audio_ms` and `perceived_latency_ms` (D-15) stop at the gateway's first outbound chunk and cannot show this number.

### Staged implementation plan, riskiest first

| Stage | Work | Why this order | Exit check |
|---|---|---|---|
| S1 (riskiest) | Contract PR (your approval) then engine slate + `update_order`: merge, resolve, per-slot cross-turn evidence, structured `data.next`, auto validate and read-back. No model, no gateway change | It touches the quantity gate, i.e. wrong-quantity-commit risk. Everything else depends on it | Unit tests for merge/evidence/next; VC-002 passes with **scripted** tool calls; existing U-01..U-30 still pass; engine-reviewer re-review |
| S2 | Gateway: route voice (and typed) through the slate behind a flag `ORDER_TOOL=slate\|legacy`; delete `pending_*`/`awaiting_*`; clarifications spoken by the model; stop suppressing audio. Fix the typed `shown_readback` bug and the client-undo scoping first (small, independent) | Removes the state-loss root cause; flag keeps the golden path available | `test_voice_gateway` rewritten around the slate; VC-001 t1-t3 and VC-002 deterministic (mock Live) pass |
| S3 | Live-model run of VC-001 t1-t3 and VC-002 with a real voice (your mic), then prompt update (`docs/AGENT_PROMPT.md` stays the source: move the VOICE/TYPED blocks out of `prompt.py`) and the catalog preload A/B | Needs a Gemini key and your voice; do after S2 is stable | counts of tool calls per turn and questions per case, measured |
| S4 | Latency: per-turn timeline trace event, catalog snapshot for resolution reads, trace writes off the critical path (flush before commit and at end), sequential-batch fix, browser audible-start event | After S3 so there is a before/after on the new tool surface. A small timeline-only shim (S0) can go first if you want a baseline of the current code | measured per-stage table replacing section 3's "unmeasured" rows |
| S5 | Metrics runner for `docs/voice_cases/` and `scripts/metrics.py` (WP-5.3), `seed/voice_test_set.json` | Needed for the numbers in the README | the metrics above, raw numerators and denominators |
| S6 | Amend (section 6), only if you choose (a) | Highest write risk, needs approval and a seed change | VC-001 t4-t5 |
| S7 | Tally connector (section 8) | Lowest priority, independent | mock-server tests |

### Scope and deadline

Today is 1 Dec; the prototype is due 6 Dec 2026, 11:59 PM IST. `docs/PLAN.md` WP-3.1's acceptance is the golden-path first
sentence, a barge-in correction and a confirm, which exists on the current branch. S1-S3 are new engine work with a frozen
contract change; `CLAUDE.md` says the PRD cut list is binding and X5 (real Tally adapter) is a stretch item, cut early.
Decide whether the review's value is (i) fixing the context-loss bug for the demo (S1-S2, smallest correct fix), or (ii)
the full redesign. If time is short, the smallest change that fixes section 2 without the new tool: keep the existing tools but
(a) persist evidence per slot across turns inside the engine, and (b) make `_has_unverified_quantity` check only changed
quantities against stored evidence. That fixes the observed bug but leaves the five-call turns.

---

## 8. Tally connector (time-boxed design)

Verified against TallyHelp pages (`help.tallysolutions.com/xml-integration/`, `/sample-xml/`, `/import-data-faq/`). The docs
are partly inconsistent and partly silent; every unverified item is marked **[unverified]** and needs a run against real
TallyPrime.

### Transport

- TallyPrime's HTTP server, default port 9000, enabled in Tally's configuration; the company must be loaded.
  Request is an HTTP POST with `text/xml`. UTF-16 is documented for special characters such as the rupee sign: send ASCII
  only (no ₹). Reply encoding handling (decode by BOM/declaration) **[unverified]**.
- Two envelope shapes appear in the docs (`HEADER > TALLYREQUEST Import / TYPE Data / ID Vouchers` with `BODY > DATA >
  TALLYMESSAGE`, and `BODY > IMPORTDATA > REQUESTDESC > REPORTNAME Vouchers` with `REQUESTDATA`). The pages do not reconcile
  them. Which one TallyPrime accepts, and whether `STATICVARIABLES/SVCURRENTCOMPANY` is required for imports, is
  **[unverified]**; the Tally Connector tool in TallyPrime can send a test request and show the reply.

### Mapping to our model

`ErpConnector` (`connectors/firestore.py:12-19`) is **read-only today**; order writes go through the engine directly against
Firestore (`commit.py`). So a Tally connector has two parts.

| Our model | Tally | Status |
|---|---|---|
| customer (`C-001`, name, aliases, route, credit_limit, status) | **Ledger** under Sundry Debtors; name = ledger name | ledger master export fields **[unverified]** |
| `customer_id` to ledger | explicit mapping file (`tally_map.yaml`: `C-001 -> "Sharma General Store"`), because Tally ledger names are the key and our IDs do not exist there | design |
| aliases, route, `avg_line_qty_by_sku`, `language` | not in Tally; stay in our store (DistroOS) | design |
| `credit_limit` | ledger credit limit field name and sign **[unverified]** | |
| outstanding | ledger **closing balance**: the export field name `ClosingBalance` is in the docs (`FETCH ClosingBalance`); Dr/Cr sign convention and bill-wise vs ledger-level **[unverified]** | |
| SKU (`SKU-ATTA-10`) | **Stock Item**; unit via mapping `bag -> Tally UOM`; price from stock item rate/price list **[unverified]**; closing quantity for stock **[unverified]** | |
| order | **Voucher** import. The docs show `VOUCHER VCHTYPE="Sales" ACTION="Create" OBJVIEW="Invoice Voucher View"`, `DATE` as `YYYYMMDD`, `VOUCHERNUMBER`, party `LEDGERENTRIES.LIST` (`ISDEEMEDPOSITIVE Yes`, negative amount), sales ledger line, and `ALLINVENTORYENTRIES.LIST` with `STOCKITEMNAME`, `RATE` like `420.00/bag`, `ACTUALQTY`/`BILLEDQTY` like ` 5 bag`, `AMOUNT`, `ACCOUNTINGALLOCATIONS.LIST` | verified shape for **Sales**; the sample on the page does not itself balance, so do not copy its numbers |
| order as a **Sales Order** | the pages do not state a Sales Order voucher type, order number or due-date elements for XML | **[unverified]**. Design choice: our confirmed order debits the ledger and decrements stock, which is closer to a Sales invoice; a rep order that should not post is a Sales Order. Decide with the accountant; needs real Tally to learn the XML |
| undo | `ACTION="Cancel"` or `"Delete"` keyed by DATE, voucher number and VCHTYPE (documented) | needs real Tally |

Where Tally sits: **recommended outbox design** for the prototype: the engine keeps committing to DistroOS (it is the
transaction, idempotency and trace store); a post-commit step posts the voucher to Tally and records `tally_status` and the
voucher id on the order (additive contract field, needs approval). Making Tally the system of record would lose the engine's
transactional stock/credit checks, because Tally's HTTP interface has no transactions.

### Errors: HTTP 200 on failure

The docs show failures **in the body**: a `RESPONSE` with counters `CREATED, ALTERED, DELETED, LASTVCHID, LASTMID, COMBINED,
IGNORED, ERRORS, CANCELLED`, a `STATUS` of 1 (success) or 0 (failure), and `LINEERROR` text (example: "Voucher totals do not
match!"). Whether the HTTP status is 200 on failure is **not stated**; assume it can be. The connector therefore treats an
import as successful only if, after parsing the XML: no `LINEERROR`, `ERRORS == 0`, and `CREATED + ALTERED >= 1` with the
expected voucher id. Anything else (empty body, non-XML text, `IGNORED > 0`, `COMBINED > 0`, missing counters, connection
refused, timeout) is a failure with a typed error. Tally also logs to `Tally.imp` on its own machine; not usable remotely.

### Idempotency: a retry must not double-post

Tally has no idempotency header. Documented hooks: the voucher's `REMOTEID` attribute ("unique id has to be provided" by
third-party apps) and a GUID setting "Overwrite voucher when a voucher with same GUID exists" (Yes: same GUID overwrites;
No: duplicate). Which attribute the matching uses on re-import is **not stated** **[unverified]**, and the setting is
company configuration we do not control. So the connector does not rely on it alone:

1. Key: our order id (`A-1042`) as `VOUCHERNUMBER` and a deterministic `REMOTEID` derived from the engine's
   `idempotency_key` (`commit.py:23-24`).
2. Before every post, query Tally for a voucher with that number (a collection/export request; exact TDL
   **[unverified]**). If found, return it as `IDEMPOTENT_REPLAY` and do not post.
3. On timeout or lost response, repeat step 2 before retrying (the voucher may have been created).
4. Record the Tally voucher id on the order so replays are local.

### Mock Tally server and tests

A small in-process HTTP server (`tests/mock_tally.py`, FastAPI or stdlib) bound to a free port, speaking the same envelope:
it parses the request, validates masters against a fixture (ledgers, stock items), checks debit = credit, dedupes by
`REMOTEID`/voucher number as a *switchable* behaviour (to test both company settings), and replies HTTP 200 with the
`RESPONSE` counters. Connector tests run against it:

- success: `CREATED=1`, voucher id parsed;
- retry after a lost response: second post is not sent, replay returned (dedupe path);
- failure with **HTTP 200**: totals mismatch (`LINEERROR`, `ERRORS=1`) must raise, not succeed;
- unknown ledger and unknown stock item (message text is invented in the mock, labelled as such);
- `IGNORED>0`, empty body, non-XML body, malformed XML, connection refused, timeout, HTTP 500;
- encoding: request is ASCII, reply in UTF-8 and UTF-16 fixtures.

The mock encodes my reading of the docs, so passing it proves the connector's parsing and retry logic, **not** that TallyPrime
accepts the request.

### Needs real TallyPrime vs does not

| Needs real TallyPrime (Windows; educational mode is enough for syntax, with date limits I recall but did not verify) | Does not |
|---|---|
| Which envelope shape is accepted; `SVCURRENTCOMPANY` requirement | XML builders and the response parser |
| Real response bodies and HTTP status on each failure | Error classification, retry and replay logic |
| Sales vs Sales Order XML, required voucher fields, sign conventions | Mapping tables and `tally_map.yaml` loading |
| Ledger/stock-item export TDL, `ClosingBalance` sign, credit-limit field | Idempotency logic (against the mock) |
| `REMOTEID`/GUID re-import behaviour under both company settings | Outbox wiring and trace events |
| UTF-16 reply handling, behaviour with no company loaded | |

Nothing here needs cloud access. Estimated effort: connector + mock + tests about one working day; the real-Tally pass is
unscheduled until a Windows machine is available.

---

## Decisions I need from you

1. Approve a contract PR for the `update_order` tool and the `orders.replaces/replaced_by` fields, or keep the smaller fix
   (section 7 "Scope and deadline").
2. Edit after confirm: (a) amend as one transaction with T1-only v1, (b) undo and re-enter only, or (c) other.
3. Seed `SKU-ATTA-20` at price 820, stock 100, and the "6 bags of 20 kg" reading in VC-001.
4. Approve a `ws_protocol.md` change for an audible-start client event and a richer `latency` event, or keep gateway-only timing.
5. Whether the typed `shown_readback` bug and the client-undo scoping can be fixed now as small separate commits.
