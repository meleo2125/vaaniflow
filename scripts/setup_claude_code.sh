#!/usr/bin/env bash
# One-time Claude Code setup for each teammate. Safe to re-run.
# Requires: claude (Claude Code CLI), node/npm (npx), uv, python3.
set -u
cd "$(dirname "$0")/.."

echo "== 1. Plugins from the official marketplace (project scope, recorded in .claude/settings.json)"
if command -v claude >/dev/null 2>&1; then
  claude plugin marketplace add anthropics/claude-plugins-official 2>/dev/null || true
  for p in pyright-lsp typescript-lsp context7 security-guidance commit-commands frontend-design feature-dev; do
    claude plugin install "$p@claude-plugins-official" --scope project || echo "!! could not install $p (open /plugin and check Errors tab)"
  done
else
  echo "-- 'claude' CLI not on PATH: skipping plugin install."
  echo "   Install the plugins from the desktop app instead (+ > Add plugins): pyright-lsp typescript-lsp context7 security-guidance commit-commands frontend-design feature-dev"
fi

echo "== 2. Language server binaries (needed by the LSP plugins)"
command -v pyright-langserver >/dev/null || npm install -g pyright
command -v typescript-language-server >/dev/null || npm install -g typescript-language-server typescript

echo "== 3. Google skills for Claude Code (installed into .claude/skills of this project)"
npx -y skills add google-gemini/gemini-skills --skill gemini-live-api-dev --agent claude-code -y || echo "!! gemini-live-api-dev failed"
npx -y skills add google-gemini/gemini-skills --skill gemini-api-dev --agent claude-code -y || echo "!! gemini-api-dev failed"

echo "== 4. ADK docs MCP server (also declared in .mcp.json; approve it on first run)"
echo "   Claude Code will ask to approve the project MCP server from .mcp.json."

echo "== 5. Optional: Google Agents CLI skills (scaffold, eval, deploy). Run only after reading docs/CLAUDE_CODE_SETUP.md section 4"
echo "   uvx google-agents-cli setup"

echo "== 6. Optional community skills (see docs/CLAUDE_CODE_SETUP.md section 7). Run with OPTIONAL=design or OPTIONAL=security"
if [ "${OPTIONAL:-}" = "design" ]; then
  claude plugin marketplace add pbakaus/impeccable || echo "!! impeccable marketplace failed"
fi
if [ "${OPTIONAL:-}" = "security" ]; then
  npx -y skills add https://github.com/cloudflare/security-audit-skill --skill security-audit --agent claude-code -y || echo "!! security-audit failed"
fi

echo "Done. Start Claude Code in this folder, run /plugin and /mcp to verify, then see docs/KICKOFF.md."
