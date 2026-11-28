---
name: verify-golden-path
description: Verify the VaaniFlow golden path against docs/DEMO_SCRIPT.md and docs/TEST_PLAN.md section 4. Use before recording the demo video, before merging a level, or when the user asks "does the demo work".
---
1. Reset data: `POST /api/seed/reset` (or `uv run python scripts/seed.py --reset`). Confirm C-001 outstanding 33,600, atta stock 200, Parle-G stock 80.
2. Drive the golden path using `scripts/replay.py` with the recorded or TTS audio for the five lines in docs/DEMO_SCRIPT.md section 3, or text input if audio is not available yet.
3. Check each of the 8 pass criteria in docs/TEST_PLAN.md section 4 against Firestore and the trace events. Mark each pass/fail with the evidence (document ids, numbers).
4. Expected end state: order A-xxxx confirmed for 12,900, stock atta 175 and Parle-G 70, C-001 outstanding 46,500, one approval AP-xxxx approved, trace has heard, tool_call, policy, human_gate, commit, speak.
5. Then undo and confirm numbers return to the start values.
6. Report failures with the smallest next action. Do not change code in this skill.
