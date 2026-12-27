#!/bin/bash
# Usage: mkwork.sh <round>  - frozen copy of what the verifier reads (CLAUDE.md, camp_run CLAUDE.local.md, docs) + the shim
SIM_HOME="${SIM_HOME:-/Users/taejin/Project/tj_finance/logs/verify_sim}"
R="$1"; HERE="$(cd "$(dirname "$0")" && pwd)"; SRC="$(cd "$HERE/../.." && pwd)"   # docs of the checkout this script is in
W="$SIM_HOME/work_$R"; rm -rf "$W"; mkdir -p "$W/scripts" "$W/docs/verification"
cp "$SRC/CLAUDE.md" "$W/CLAUDE.md"
cp /Users/taejin/Project/tj_finance/.claude/worktrees/camp_run/CLAUDE.local.md "$W/CLAUDE.local.md"
cp "$SRC/docs/verification/"*.md "$W/docs/verification/"
cp "$SRC/docs/PARSING_RULES.md" "$W/docs/PARSING_RULES.md"
# 2026-10-12: rule bodies moved to docs/rules/ (PARSING_RULES.md is the entry + index)
mkdir -p "$W/docs/rules" && cp "$SRC/docs/rules/"*.md "$W/docs/rules/"
cp "$HERE/vq_shim.py" "$W/scripts/vq.py"
echo "work_$R ready"
