# Voice acceptance cases

One YAML file per case, `VC-NNN-<slug>.yaml`. A case is a scripted conversation with expectations that are
checked against **measured output** (final Firestore documents, trace events, WS events), never against settings.
Numbers come from `docs/SEED_DATA.md` plus any `seed_additions`. Status of the runner: not built (see
`docs/REVIEW_VOICE.md` section 7); until then a case is also a manual script.

## Format

```yaml
id: VC-001
title: short name
status: active | pending-decision        # pending-decision = depends on an open decision, not run in CI
pack: distributor_orders
rep: R-01
seed: reset                              # run POST /api/seed/reset (or scripts/seed.py --reset) first
seed_additions: []                       # records the case needs that are not in seed/ yet (see the case)
assumptions: []                          # things the case author assumed; each is an open question
turns:
  - id: t1
    say:                                 # the same utterance in the variants the replay set should cover
      hinglish: "..."
      devanagari: "..."                  # optional
    expect:
      max_tool_calls: 1                  # tool calls the model may make for this turn (engine calls, from trace)
      max_questions: 0                   # agent questions allowed (read-back "Confirm karun?" is not counted)
      slate:                             # server-side draft after the turn (measured from engine state)
        customer: C-001
        lines: [{sku: SKU-ATTA-10, qty: 5}]
      readback:                          # present only when a read-back must be spoken this turn
        total: 2100
        must_say: ["Sharma", "5", "bag", "2,100"]   # checked against the output transcript
      must_not: [confirm_order]          # tools that must not be called this turn
after:                                   # checked once, after the last turn, from Firestore
  orders: []
  stock: {}
  customers: {}
  ledger: []
metrics:                                 # per-case budgets, aggregated by scripts/metrics.py
  unnecessary_questions: 0
  wrong_item_or_qty_commits: 0
  audible_latency_ms_p50: null           # last spoken word -> first audible reply; null = report only
```

Rules for writing a case:

- Put the rep's words exactly as spoken, once per script variant. Do not paraphrase the agent's replies:
  assert facts (customer, items, quantities, total), not wording.
- Every number in `expect` must be derivable from the seed (price x quantity). Show the arithmetic in a comment.
- `max_questions` counts agent questions not required by the engine's `data.next` at that moment (see
  `docs/REVIEW_VOICE.md` section 7).
- A case never assumes a model behaviour the engine does not enforce; the engine-enforced parts go under `after`.
