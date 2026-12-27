#!/bin/bash
# Read-only verifier A/B run: the production prompt and tool permissions, against a frozen slot
# snapshot, with scripts/vq.py replaced by vq_shim.py (writes go to actions.jsonl, not the DB).
# Usage: SNAPDIR=<snap dir> [EFFORT=medium] [GROUP=4] [TASK=finding|full|recheck|note] run.sh <round> <model> <rep> [start] [end]
#   EFFORT  adds --effort; GROUP puts up to N consecutive slots of one company in one session; TASK takes only the
#   manifest entries of that task (golden.py snapshots).
# Layout under $SIM_HOME (default logs/verify_sim): work_<round>/ (frozen docs + shim), runs/<round>/<arm>/<i>/
#   with arm = <model>[-<effort>][-g<N>]_<rep>
SIM_HOME="${SIM_HOME:-/Users/taejin/Project/tj_finance/logs/verify_sim}"
SNAPDIR="${SNAPDIR:-$SIM_HOME/snap}"
PY=/Users/taejin/Project/tj_finance/.venv/bin/python
ROUND="$1"; MODEL="$2"; REP="$3"; START="${4:-0}"; END="${5:-999}"
EFFORT="${EFFORT:-}"; GROUP="${GROUP:-1}"; TASK="${TASK:-}"
MAX_TURNS="${SIM_MAX_TURNS:-60}"               # per slot, as in scripts/verify_runner.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
SNAPDIR="$(cd "$SNAPDIR" && pwd)" || exit 1    # the loop runs in another directory
W="$SIM_HOME/work_$ROUND"
ARM="$MODEL${EFFORT:+-$EFFORT}"; [ "$GROUP" -gt 1 ] && ARM="$ARM-g$GROUP"
ARM="${ARM}_$REP"
PLAN="$("$PY" "$HERE/plan.py" "$SNAPDIR" "$GROUP" "$TASK" "$START" "$END")" || exit 1
cd "$W" || exit 1
while read -r idx slots <&3; do
  [ -n "$idx" ] || continue
  [ -e "$SIM_HOME/STOP" ] && { echo "STOP"; exit 0; }
  outs=(); for i in ${idx//,/ }; do outs+=("$SIM_HOME/runs/$ROUND/$ARM/$i"); done
  n=${#outs[@]}
  [ -s "${outs[$((n - 1))]}/claude.json" ] && continue
  for d in "${outs[@]}"; do rm -rf "$d"; mkdir -p "$d"; echo "$n" > "$d/share"; done
  prompt="$(cat "$W/docs/verification/verify_prompt.md")"
  if [ "$TASK" = note ]; then          # golden_note.py snapshots: the table-scope prompt, one filing per slot
    prompt="$(cat "$W/docs/verification/verify_prompt_scope.md")

  ---
  이번 실행의 scope: note
  이번 실행의 슬롯: $slots   (run_id=sim)"
  elif [ "$n" -gt 1 ]; then
    prompt="$prompt

$(cat "$W/docs/verification/verify_prompt_group.md")

  ---
  이번 실행의 슬롯 묶음(이 순서대로): ${slots//,/, }   (run_id=sim)"
  else
    prompt="$prompt

  ---
  이번 실행의 슬롯: $slots   (run_id=sim)"
  fi
  prompt="$prompt
  임시 파일(이슈 JSON 등)은 ${outs[0]} 아래에만 쓴다."
  echo "$(date '+%H:%M:%S') [$ROUND $ARM $idx] $slots start"
  SIM_SNAP="$SNAPDIR" SIM_OUT="$(IFS=,; echo "${outs[*]}")" SIM_SLOT="$slots" \
  perl -e 'alarm shift; exec @ARGV' 2700 \
    claude -p "$prompt" --output-format stream-json --verbose --max-turns "$((MAX_TURNS * n))" --model "$MODEL" \
    ${EFFORT:+--effort "$EFFORT"} --chrome --permission-mode dontAsk \
    --allowedTools "Read" "Grep" "Glob" "Bash($PY scripts/vq.py:*)" "Write(/${outs[0]}/**)" "mcp__claude-in-chrome__*" \
    --disallowedTools "Edit" "NotebookEdit" "Bash(git:*)" "Bash(python3:*)" "Bash(psql:*)" \
    > "${outs[0]}/claude.json" 2> "${outs[0]}/claude.err" < /dev/null
  rc=$?
  for d in "${outs[@]:1}"; do cp "${outs[0]}/claude.json" "$d/claude.json"; done
  echo "$(date '+%H:%M:%S') [$ROUND $ARM $idx] $slots rc=$rc"
  sleep 3
done 3<<< "$PLAN"
