# VaaniFlow

Speak once, the transaction is done. A real-time voice agent (Gemini Live API + ADK) that turns a Hinglish instruction into a
validated, approved and audited business transaction, with a human in the loop only where judgment is needed.

Team Context Overflow. Hackathon: Build with Google Gemini, PS 02 (Voice-Driven Agentic Workflow Automation).

Start here: `CLAUDE.md` -> `docs/CLAUDE_CODE_SETUP.md` (plugins, skills, hooks) -> `docs/KICKOFF.md` (first prompts per person) -> `docs/PRD.md` -> `docs/ARCHITECTURE.md` -> `docs/PLAN.md`.

Three screens, one engine:
- `/rep`   the rep's voice app (phone)
- `/trace` the glass-box action trace with latency and human gates
- `/erp`   DistroOS, the mock distributor back office that updates live when the agent acts
Plus WhatsApp for owner approvals and retailer confirmations.
