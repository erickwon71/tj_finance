#!/bin/bash
# Start the operations session that Claude Duet talks to (Remote Control name "tj-runner-ops"). Works from any folder:
#   /Users/taejin/Project/tj_finance/scripts/ops_session.sh
# It runs in its own folder (the main checkout allows psql/python without asking) and the one allowed command is passed as a
# flag: allow rules in that folder's settings.json are ignored until the folder itself is trusted, and no trust dialog appears
# because its parent already is (2026-12-26). Docs: docs/verification/WORKFLOW.md section 5-0b
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
OPS_DIR="${OPS_DIR:-/Users/taejin/Project/tj_ops}"
if pgrep -f "^claude --remote-control tj-runner-ops" >/dev/null 2>&1; then echo "관제 세션이 이미 켜져 있다. 그 창에서 /exit 한 뒤 다시 실행."; exit 1; fi
mkdir -p "$OPS_DIR/.claude"
cp "$REPO/docs/verification/ops_duet/ops_session_prompt.md" "$OPS_DIR/CLAUDE.md"
cp "$REPO/docs/verification/ops_duet/settings.json" "$OPS_DIR/.claude/settings.json"
cd "$OPS_DIR"
exec caffeinate -i claude --remote-control tj-runner-ops --model sonnet --permission-mode dontAsk \
  --allowedTools "Bash(/Users/taejin/Project/tj_finance/scripts/ops_ctl.sh:*)" "$@"
