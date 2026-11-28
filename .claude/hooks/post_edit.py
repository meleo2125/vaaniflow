#!/usr/bin/env python3
"""PostToolUse hook: format Python files with ruff, and warn if business collections are written outside the engine.
Reads the hook JSON from stdin. Never blocks (always exits 0); prints warnings to stderr so Claude sees them."""
import json, re, subprocess, sys

try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)

path = (data.get("tool_input") or {}).get("file_path", "") or ""
if not path.endswith(".py"):
    sys.exit(0)

subprocess.run(["ruff", "format", path], capture_output=True)
subprocess.run(["ruff", "check", "--fix", "-q", path], capture_output=True)

# The one rule: only app/engine may write business collections.
BUSINESS = r"(customers|skus|orders|ledger|stock_movements|approvals|deliveries|idempotency)"
WRITE = r"\.(set|update|delete|add|create)\("
if "/app/engine/" not in path and "/tests/" not in path and "/scripts/" not in path:
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        sys.exit(0)
    if re.search(rf"collection\(\s*['\"]{BUSINESS}['\"]\s*\).*{WRITE}", text, re.S):
        print(f"WARNING: {path} appears to write a business collection outside app/engine. "
              "CLAUDE.md rule: only engine.commit_* may write business data.", file=sys.stderr)
sys.exit(0)
