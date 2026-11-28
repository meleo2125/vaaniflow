---
name: start-work-package
description: Start a VaaniFlow work package. Use when the user says "start WP-x.y", "start SP1/SP2/SP3", or "do the next work package". Reads the plan, checks level order, creates the branch and a short checklist.
---
1. Read CLAUDE.md, docs/DECISIONS.md and the work package in docs/PLAN.md (arg = WP id, for example WP-2.1 or SP1). If no arg, take the first `todo` row in the PLAN status table whose level is the lowest unfinished one.
2. Check the ladder rule: the previous level's acceptance must be marked done in the status table. If not, say so and stop.
3. Check ownership in CLAUDE.md. Only edit the directories that package's owner has. Contracts are frozen: if you need a change, stop and propose it.
4. `git switch -c wp-<id>-<slug>`.
5. Create a task list from the package's Do and Acceptance lines. Write tests first where docs/TEST_PLAN.md lists them.
6. Consult the matching Google skill before writing Gemini or ADK code (see CLAUDE.md "Tooling").
7. When done: run the tests, update the PLAN status table, note new decisions via the record-decision skill, and summarize in 3 lines.
