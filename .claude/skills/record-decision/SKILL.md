---
name: record-decision
description: Record a technical decision or open question in docs/DECISIONS.md. Use whenever a spike result, fallback, or scope change is decided, or when the 90-minute blocker timebox forces a fallback.
---
1. Read docs/DECISIONS.md and find the next free D-number.
2. Append a table row: `| D-nn | decision in one sentence | reason in one sentence |`. For unresolved items add an `OQ-n` line under Open questions instead.
3. If the decision changes a contract (contracts/*), a policy rule, or the PRD, say which file needs a separate PR and do not edit it in the same commit.
4. Keep entries factual: include measured numbers (latency, model id, region) when from a spike.
