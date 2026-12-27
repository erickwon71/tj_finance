#!/bin/bash
# Reload worker: runs `vq.py batch reload <id>` for batches the fix side has already pushed and approved.
#
# Why a second worktree: a reload takes hours and, in the fix worktree, froze every code change meanwhile (a lazy import could
# read half-edited code). Here the code is always `origin/main`, pinned, so the fix session can keep working.
#
# Run it in the reload worktree (camp_reload, detached at origin/main), inside tmux window `fix_reload`:
#   cd /Users/taejin/Project/tj_finance/.claude/worktrees/camp_reload && caffeinate -i scripts/reload_worker.sh
# Stop it gracefully (the running batch finishes first):
#   touch ~/.claude/notify/STOP_RELOAD
#
# Design: docs/plans/verification_workflow_orchestration_2026-12-20.md section 3-2
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VQ_PYTHON:-/Users/taejin/Project/tj_finance/.venv/bin/python}"
VQ=("$PY" scripts/vq.py)
STOP_FILE="${STOP_RELOAD_FILE:-$HOME/.claude/notify/STOP_RELOAD}"
NOTIFY="${NOTIFY:-$HOME/.claude/notify/telegram.sh}"
LOG_ROOT="$ROOT/logs/reload_worker"
POLL="${RELOAD_POLL:-300}"                  # seconds between looks at the queue
MIN_FREE_GB="${VQ_MIN_FREE_GB:-50}"
FAIL_FILE="$LOG_ROOT/consecutive_failures"
MAX_FAILS="${RELOAD_MAX_FAILS:-3}"

# shellcheck source=scripts/fix_lib.sh
. "$ROOT/scripts/fix_lib.sh"
# shellcheck source=scripts/git_lock_lib.sh
. "$ROOT/scripts/git_lock_lib.sh"
# shellcheck source=scripts/ops_lib.sh
. "$ROOT/scripts/ops_lib.sh"

SELF="$ROOT/scripts/reload_worker.sh"
code_sum() { cat "$SELF" "$ROOT/scripts/git_lock_lib.sh" "$ROOT/scripts/fix_lib.sh" "$ROOT/scripts/ops_lib.sh" | shasum | cut -d' ' -f1; }
SELF_SUM="$(code_sum)"

notify() {
  [ -x "$NOTIFY" ] || return 0
  local st=queued
  "$NOTIFY" "$1" >/dev/null 2>&1 && st=sent
  printf '%s  reload    %s %s\n' "$(date '+%m-%d %H:%M:%S')" "$st" "$1" >> "$HOME/.claude/notify/sent.log"
}

free_gb() { df -g /opt/homebrew/var 2>/dev/null | awk 'NR==2 {print $4}'; }

main() {
  "${VQ[@]}" whoami | grep -q '"role": "fix"' || { fix_log "이 워크트리의 DB 역할이 fix 가 아니다 - .env 의 DATABASE_URL 확인"; exit 1; }
  mkdir -p "$LOG_ROOT"
  fix_log "reload 워커 시작 (poll=${POLL}s, 사전 승인 범위: note/biz ≤ ${FIX_APPROVED_RELOAD_MAX}필링 또는 답이 온 A 판단)"

  ops_runner_begin reload
  trap 'exit 130' INT
  trap 'ops_runner_exit reload $?' EXIT

  while :; do
    if [ -e "$STOP_FILE" ]; then fix_log "STOP 파일 발견 - 정지"; exit 0; fi
    ops_supervise

    free=$(free_gb)
    if [ -n "$free" ] && [ "$free" -lt "$MIN_FREE_GB" ]; then
      fix_log "디스크 여유 ${free}GB < ${MIN_FREE_GB}GB - 정지"
      notify "[fix_reload 정지] 디스크 여유 ${free}GB (<${MIN_FREE_GB}GB)"
      exit 4
    fi

    # Two reloads must never overlap (the same note_lines rows). Any worktree counts, e.g. an interactive session.
    if reload_running; then
      fix_log "batch reload 가 이미 실행 중 - 대기"
      sleep "$POLL"; continue
    fi

    if ! q="$(queue_json)"; then fix_log "큐 조회 실패(DB 확인) - 다음 주기에 재시도"; sleep "$POLL"; continue; fi
    id="$(pick_reload_batch "$q")"
    if [ -z "$id" ]; then sleep "$POLL"; continue; fi

    # The reload gate demands HEAD on origin/main (and not behind it): follow origin/main first.
    git fetch -q origin main || { fix_log "git fetch 실패 - 다음 주기에 재시도"; sleep "$POLL"; continue; }
    clear_dead_lock
    if ! git merge --ff-only -q origin/main; then
      fix_log "ff-only 실패 - 워커 정지"
      notify "[fix_reload 정지] camp_reload 코드 동기화(ff-only) 실패 - 로컬 변경 확인 필요"
      exit 3
    fi
    # The worker used to keep its first code until a person restarted it.
    if [ "$(code_sum)" != "$SELF_SUM" ]; then fix_log "워커 스크립트가 갱신됨 - 새 버전으로 재시작"; exec "$SELF"; fi

    day_dir="$LOG_ROOT/$(date '+%Y-%m-%d')"; mkdir -p "$day_dir"
    logf="$day_dir/batch_${id}_$(date '+%H%M%S').log"
    fix_log "batch reload $id 시작 (HEAD $(git rev-parse --short HEAD)) -> $logf"
    # --sd: read the XML from the SD-card mirror (falls back to the NAS path per file); a NAS outage (2026-12-21) failed 36,598 filings of batch 421
    "${VQ[@]}" batch reload "$id" --sd > "$logf" 2>&1
    rc=$?
    summary="$(tail -12 "$logf" | tr -d '\n' | cut -c1-300)"
    fix_log "batch reload $id 종료(rc=$rc): $summary"

    if [ "$rc" -eq 0 ]; then
      fail_count "$FAIL_FILE" ok >/dev/null
    else
      n="$(fail_count "$FAIL_FILE" fail)"
      if [ "$n" -ge "$MAX_FAILS" ]; then
        fix_log "연속 ${n}회 실패 - 워커 정지"
        notify "[fix_reload 정지] batch reload 연속 ${n}회 실패(마지막 배치 $id, rc=$rc) - 로그: $logf"
        exit 5
      fi
    fi
    sleep 30
  done
}

main "$@"
exit $?
