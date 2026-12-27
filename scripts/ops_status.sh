#!/bin/bash
# One-screen, READ-ONLY status of the unattended load-verify-fix operation.
#   scripts/ops_status.sh
# Shows: fix_runner last jobs, reload progress, verify machine daemon, pending decisions, work-order queue, usage, stop files.
# It writes nothing (no DB write, no file, no message), so any worktree or the coordination session may run it.
# Design: docs/plans/verification_workflow_orchestration_2026-12-20.md section 3-4
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VQ_PYTHON:-/Users/taejin/Project/tj_finance/.venv/bin/python}"
VQ=("$PY" scripts/vq.py)
MAIN_REPO="${TJ_MAIN_REPO:-/Users/taejin/Project/tj_finance}"
WT_ROOT="$MAIN_REPO/.claude/worktrees"

# shellcheck source=scripts/fix_lib.sh
. "$ROOT/scripts/fix_lib.sh"

hr() { printf '\n== %s ==\n' "$1"; }

hr "fix 러너 (camp_err_review) 마지막 회차"
runs="$WT_ROOT/camp_err_review/logs/fix_runner/runs.tsv"
if [ -s "$runs" ]; then tail -4 "$runs" | cut -c1-160; else echo "(기록 없음 - 러너가 아직 돈 적 없음)"; fi
pgrep -af "$FIX_RUNNER_PROC_PATTERN" >/dev/null 2>&1 && echo "상태: 실행 중" || echo "상태: 정지(tmux fixit 에서 scripts/fix_runner.sh 시작 필요)"

hr "재적재"
if pgrep -fl "$RELOAD_PROC_PATTERN" >/dev/null 2>&1; then
  pgrep -fl "$RELOAD_PROC_PATTERN" | sed 's/^/실행 중: /' | cut -c1-120
else
  echo "실행 중인 batch reload 없음"
fi
q="$(queue_json)" || { echo "큐 조회 실패(DB 확인)"; q='{"batches":[],"groups":[],"decisions":[]}'; }
jq -r '.batches[] | select(.status == "reloading") | "  batch \(.batch_id) [\(.scope)] \(.rule_id // "-") 재적재 대기 \(.n_to_reload)건 · fixing \(.n_fixing)건 — \(.title[0:60])"' <<<"$q"
for d in "$WT_ROOT"/camp_reload/logs/reload_worker "$WT_ROOT"/camp_err_review/logs/reload_worker; do
  latest="$(ls -t "$d"/*/batch_*.log 2>/dev/null | head -1)"
  [ -n "$latest" ] && printf '  최근 워커 로그: %s -> %s\n' "$latest" "$(command grep -aE '^\s+\[[0-9]+/' "$latest" | tail -1)"
done
pgrep -f "$RELOAD_WORKER_PROC_PATTERN" >/dev/null 2>&1 && echo "reload 워커: 실행 중" || echo "reload 워커: 정지(tmux fix_reload 에서 scripts/reload_worker.sh 시작 필요)"

hr "검증 기계 데몬 (verify_machine)"
if pgrep -f "$MACHINE_DAEMON_PROC_PATTERN" >/dev/null 2>&1; then echo "실행 중"; else echo "정지"; fi
log="$WT_ROOT/camp_run/logs/machine_daemon.log"
[ -f "$log" ] && tail -2 "$log" | cut -c1-160

pgrep -f "$VERIFY_RUNNER_PROC_PATTERN" >/dev/null 2>&1 && echo "verify 러너: 실행 중" || echo "verify 러너: 정지"

hr "영역별 진척 (본문 report / biz / note)"
"${VQ[@]}" status --json 2>/dev/null | jq -r '.scopes | to_entries[] | "  \(.key): 필링 \(.value.filings) · 남은 이슈 \(.value.issues) · 미대조 \(.value.unchecked) · 모델 대기 슬롯 \(.value.model_ready) · 표본(audit) 대기 \(.value.audit_waiting)"'

hr "수정 대기 묶음 (러너가 집는 순서)"
new_groups "$q" | sed 's/^/  /'
blocked="$WT_ROOT/camp_err_review/logs/fix_runner/state/blocked_jobs.tsv"
[ -s "$blocked" ] && { echo "  막힌 일:"; tail -5 "$blocked" | cut -f2,3 | cut -c1-160 | sed 's/^/    /'; }

hr "대기 중인 판단 (사용자 답 필요)"
jq -r '.decisions[]? | select(.status != "answered") | "  #\(.decision_id) [\(.category)] batch=\(.batch_id // "-") \(.question[0:80])"' <<<"$q"

hr "작업 지시서 큐"
for s in pending running done blocked; do
  n="$(ls "$FIX_ORDERS_DIR/$s"/*.md 2>/dev/null | wc -l | tr -d ' ')"
  printf '  %-8s %s\n' "$s" "$n"
done
printf '  자동 지시서(opus) 오늘 %s/%s건\n' "$(auto_order_count "$WT_ROOT/camp_err_review/logs/fix_runner/state")" "$FIX_AUTO_ORDERS_PER_DAY"
ls "$FIX_ORDERS_DIR/pending"/*.md 2>/dev/null | head -5 | sed 's/^/    대기: /'
ls "$FIX_ORDERS_DIR/blocked"/*.md 2>/dev/null | head -5 | sed 's/^/    막힘: /'

hr "사용량 게이트"
"${VQ[@]}" runner budget 2>/dev/null | jq -r '"  5시간/주간 게이트 대기 \(.wait_seconds)s · 최근 7일 회차 \(.runs_7d)"' 2>/dev/null

hr "정지 파일"
for f in STOP_FIX STOP_RELOAD STOP_VERIFY STOP_MACHINE; do
  [ -e "$HOME/.claude/notify/$f" ] && echo "  있음: $f" || echo "  없음: $f"
done
echo
