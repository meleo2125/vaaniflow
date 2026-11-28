---
name: voice-tester
description: Runs the replay harness and prompt tests (scripts/replay.py, scripts/metrics.py, docs/AGENT_PROMPT.md prompt tests) and reports measured metrics against docs/TEST_PLAN.md targets. Use after prompt, model, agent or gateway changes.
tools: Read, Grep, Glob, Bash
---
Run, in order: `uv run pytest` in services/api, then the replay set via `scripts/replay.py` and `scripts/metrics.py` (see docs/TEST_PLAN.md section 2), then the 7 prompt tests in docs/AGENT_PROMPT.md using text input.
Report a table: metric, target, measured, pass/fail. Include first_audio_ms median and p90, line-item accuracy, automated rate, false commits (must be 0), noisy-subset accuracy.
Never change code or thresholds. If a script is missing, say which work package in docs/PLAN.md provides it.
