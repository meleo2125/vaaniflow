# CLAUDE CODE SETUP

What is pre-wired in this repo, what each teammate runs once, and what to add later. Checked against current docs on 28 Nov 2026. Plugin and skill catalogs change often: if a name fails to install, open `/plugin` (Discover and Errors tabs) and search.

## 0. Principle
More is not better. Every plugin, skill and MCP server adds context cost on each turn. Start with the small set below. Use `claude plugin details <name>` to see what a plugin costs, and the **Not used recently** list in `/plugin` to prune.
Anything from a third-party or community marketplace can run code through hooks and MCP servers: read it before installing.

## 1. Already in the repo (committed, works after `git clone`)
| File | What it does |
|---|---|
| `CLAUDE.md` | Always-on rules. Has a Tooling section telling Claude which skill to consult for Gemini, ADK, UI work. |
| `.claude/settings.json` | Denies reading `.env` and service-account files; allows safe test/lint/git-read commands without prompts; lists the project plugins (see section 2); registers the post-edit hook. |
| `.claude/hooks/post_edit.py` | After every Python edit: `ruff format` + `ruff check --fix`, and prints a warning if code outside `app/engine` writes a business collection (the one rule). Never blocks. |
| `.mcp.json` | ADK docs MCP server (`mcpdoc` reading `https://adk.dev/llms.txt`) so Claude can look up current ADK docs. Needs `uv`. Claude Code asks you to approve it on first run. |
| `.claude/agents/engine-reviewer.md` | Subagent: reviews engine changes against `POLICY_RULES.md` (read-only). |
| `.claude/agents/voice-tester.md` | Subagent: runs replay + prompt tests and reports the metrics table (read-only). |
| `.claude/skills/start-work-package` | `/start-work-package WP-2.1`: reads the plan, enforces level order and ownership, makes the branch, writes the checklist. |
| `.claude/skills/verify-golden-path` | `/verify-golden-path`: reset data, drive the demo path, check the end state numbers. |
| `.claude/skills/record-decision` | `/record-decision`: appends to `docs/DECISIONS.md`. |
| `scripts/setup_claude_code.sh` | One-time install of plugins, language servers and Google skills (below). |

## 2. Plugins (official marketplace `claude-plugins-official`)
Installed by the setup script at project scope. Committing `.claude/settings.json` turns them on for the team, but each person must still install once (that is what the script does).
| Plugin | Why we want it |
|---|---|
| `pyright-lsp` | Python type errors and go-to-definition after every edit (needs `pyright-langserver`, from `npm i -g pyright`). |
| `typescript-lsp` | Same for the React app (needs `typescript-language-server typescript`). |
| `context7` | Up-to-date library docs lookup (FastAPI, firebase-admin, rapidfuzz, React, Vite...). |
| `security-guidance` | Edit-time security warnings, useful because we handle webhooks and tokens. |
| `commit-commands` | `/commit-commands:commit`, push, PR. |
| `frontend-design` | Better-looking `/rep`, `/trace`, `/erp` (judges look at the UI). |
| `feature-dev` | Guided feature development with subagents for bigger work packages. |

Optional, add when you need them (all exist in the official marketplace):
| Plugin | When |
|---|---|
| `github` | If you want Claude to manage issues and PRs through the GitHub MCP server (needs a token). `gh` CLI also works. |
| `firebase` | Firestore rules, emulator, hosting help. |
| `firestore-native` | Direct Firestore database tools (Google Cloud). Careful: it can write. Point it only at the emulator or a throwaway project. |
| `playwright` | Browser tests and screenshots of `/erp` and `/trace` for the README and video. Microphone-driven `/rep` is hard to automate: use `scripts/replay.py` for voice. |
| `code-review`, `pr-review-toolkit` | Automated PR review before merging. |
| `claude-md-management`, `hookify` | Keep CLAUDE.md tidy, create hooks from plain rules. |
| `skill-creator` | Only if you decide to turn the Action Pack workflow into your own skill. |

Install a single plugin: `claude plugin install <name>@claude-plugins-official --scope project`, or `/plugin install <name>@claude-plugins-official` in a session.
The **community** marketplace (`/plugin marketplace add anthropics/claude-plugins-community`, install with `@claude-community`) holds third-party plugins: treat as untrusted. Do not install huge "everything" bundles for a short hackathon.

## 3. Google skills for Claude Code
Installed into the project's `.claude/skills` by `npx skills add ... --agent claude-code`.
| Skill | Source | Use for |
|---|---|---|
| `gemini-live-api-dev` | `google-gemini/gemini-skills` | Live API: WebSocket streaming, audio formats (input PCM 16-bit mono 16 kHz), VAD and barge-in, native audio, function calling, session resumption, ephemeral tokens. Consult before any gateway or agent code. |
| `gemini-api-dev` | `google-gemini/gemini-skills` | General Gemini API and `google-genai` SDK best practices, current model guidance, deprecated model guardrails. |
| ADK skills (`adk-dev-guide` and others) | `google/adk-docs` | ADK development lifecycle and coding guidelines, cheatsheet. The ADK repo marks the dev guide as always-active for ADK sessions. |
| `gemini-live-api` (optional) | `google/skills` | A skill for generating a Live API client that targets the **Gemini Enterprise** Live API over WebSockets, plus a demo front end. Worth reading once while we wait for the organisers' answer on what "Gemini Enterprise" means. Install command (verify first): `npx skills add google/skills --skill gemini-live-api --agent claude-code`. |
| Agents CLI skills (optional) | `uvx google-agents-cli setup` | Google's skill sets for ADK project scaffolding, evaluation, deployment (Agent Runtime, Cloud Run, GKE), publishing agents to Gemini Enterprise, tracing. Useful at WP-6.1 (deploy) and S6 (Ops agent). It scaffolds projects with its own layout: run it in a scratch folder and copy ideas, do not let it restructure this repo. |

Warning about model names: skills and docs disagree and age quickly. `docs/DECISIONS.md` OQ-2 and spike SP1 decide the model ID. If a skill says one model and DECISIONS says another, DECISIONS wins.

## 4. MCP servers
Keep it to the minimum. Installed now: `adk-docs` (in `.mcp.json`). Equivalent manual command, if you prefer user scope:
```
claude mcp add adk-docs --transport stdio -- uvx --from mcpdoc --with "mcp<2" mcpdoc --urls AgentDevelopmentKit:https://adk.dev/llms.txt --transport stdio
```
Not recommended for this project: extra database or browser MCP servers beyond the plugins above. Check `/mcp` to see what is connected.

## 5. Per-person steps
1. Install Claude Code and sign in. Tools: `uv`, Node 20+, `ruff` (comes with `uv sync`), `git`.
2. Clone the repo, then run `bash scripts/setup_claude_code.sh`.
3. Start `claude` in the repo root. Run `/plugin` (Installed tab shows the seven plugins), `/mcp` (adk-docs connected), type `/` and check that `start-work-package`, `verify-golden-path`, `record-decision` and the Google skills appear.
4. Use plan mode (Shift+Tab) for the first prompt of each work package, then let it implement.
5. Use one terminal per person, one branch per work package (CLAUDE.md ownership table) to avoid conflicts. Git worktrees are an option if one person runs two sessions.
6. Personal preferences go in `.claude/settings.local.json` (git-ignored), not in the shared settings.

## 6. Habits that save time
- Start each package with `/start-work-package <id>`; finish with the `engine-reviewer` subagent (for engine work) or `voice-tester` (for voice work).
- When Claude proposes new tools or fields, stop: `contracts/` is frozen.
- Run `/context` now and then. If MCP or plugin overhead is large, disable what you are not using.
- Before recording the demo: `/verify-golden-path` three times in a row.

## 7. Popular community skills: what we do with them
Checked 28 Nov 2026. Star counts differ a lot between directories, so none are quoted here. Read any skill's SKILL.md before installing: plugins and skills can ship scripts and hooks.
| Skill | Decision | Why |
|---|---|---|
| Karpathy-style guidelines (`forrestchang/andrej-karpathy-skills`) | **Done, no install.** The four principles are rewritten in our own words in `CLAUDE.md` "Working style". | It is one CLAUDE.md file written by a third party, not by Karpathy. Our CLAUDE.md already has the project rules, so we add the principles rather than a second always-on file. |
| Cloudflare `security-audit` | **Run once before submission** (WP-6.3). Not installed by default. | Multi-phase audit run by parallel subagents. Our attack surface is the WhatsApp webhook, the demo token, secrets and the WebSocket. Audit only our own repo. Prefer the official `cloudflare/security-audit-skill` over community mirrors. Needs Node 22.20+ for the skills CLI. |
| Impeccable (`pbakaus/impeccable`) | **Optional, pick one design skill.** Our default is the official `frontend-design` plugin. Switch to Impeccable if the UI looks generic after WP-3.2. | Builds on Anthropic's frontend-design; adds commands such as shape, critique, polish. It renames and deprecates the older `frontend-design` skill of the same repo, so do not run both. |
| UI UX Pro Max (`nextlevelbuilder/ui-ux-pro-max-skill`) | **Skip by default.** | Overlaps the same job as the two above. Large SKILL.md (about 660 lines) plus a Python search script and data files. One design skill is enough for three screens. |
| Superpowers (`obra/superpowers`) | **Not installed by default. Try on one work package at most.** | It imposes its own flow (brainstorm, plan, TDD, subagents, review). Our flow is already fixed in `docs/PLAN.md`, so it would duplicate the planning and re-open decisions in `DECISIONS.md`. Its TDD and review habits are useful for the engine only. If tried, tell Claude: the plan already exists, skip brainstorming. |

Install commands, for the ones you choose (verify in `/plugin` Discover first):
```
# design (choose one)
/plugin marketplace add pbakaus/impeccable
# security audit (run against this repo only)
npx skills add https://github.com/cloudflare/security-audit-skill --skill security-audit
# superpowers (optional trial)
/plugin install superpowers@claude-plugins-official
```
Rule of thumb for this project: more than one skill competing to do the same job makes Claude slower and less predictable. Keep one per job: design, planning, review, security.
