#!/bin/bash
# Machine-compare worker daemon: relaunches `vq.py machine run` workers whenever pending
# filings need checking, and periodically runs `vq.py machine recheck` for the fix side's
# 'fixed' issues — so nobody has to notice either queue drained and restart things by hand.
#
# Why a separate daemon: machine_pass.run()'s and .recheck()'s claim loops exit as soon as
# there is nothing to claim (must stay that way — turning either into a busy DB poll is
# worse). Reload batches and daily new filings then pile up unchecked forever, and a fix
# batch's 'fixed' issues sit unverified forever, unless something re-launches them. This
# script is that something (docs/qa/handoff_2026-09-26_full_automation.md §1, extended
# 2026-09-26 to also cover `machine recheck` — found idle with 481 'fixed' issues waiting).
#
# 2026-10-25: it also starts the model-review runner (scripts/verify_runner.sh) when slots are waiting
# for it and no runner is alive. The runner exits by itself when it finds nothing to claim, and the
# machine pass keeps producing model work (reloads, daily filings, fixed issues) - without this the
# runner stayed off for days while 15 slots waited. Plan: docs/plans/verify_runner_autostart_2026-10-25.md.
#
# Design: docs/qa/handoff_2026-09-26_full_automation.md section 1.
#
# Run it in the camp_run worktree, inside tmux:
#   caffeinate -i scripts/machine_daemon.sh 2>&1 | tee -a logs/machine_daemon.log
# Stop it gracefully (finishes the in-flight batch first):
#   touch ~/.claude/notify/STOP_MACHINE
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VQ_PYTHON:-/Users/taejin/Project/tj_finance/.venv/bin/python}"
VQ=("$PY" scripts/vq.py)
STOP_FILE="$HOME/.claude/notify/STOP_MACHINE"
NOTIFY="$HOME/.claude/notify/telegram.sh"
LOG_ROOT="$ROOT/logs/verify_runner"
# Hard cap on concurrent machine-compare processes. Any env override above this is clamped down,
# so the sharding can never exceed MAX_WORKERS at once (the waves run one after another).
MAX_WORKERS=6
WORKERS="${VQ_MACHINE_WORKERS:-6}"
SCOPE_WORKERS="${VQ_SCOPE_WORKERS:-3}"     # workers per table scope (biz / note) wave
(( WORKERS > MAX_WORKERS )) && WORKERS=$MAX_WORKERS
(( SCOPE_WORKERS > MAX_WORKERS )) && SCOPE_WORKERS=$MAX_WORKERS
SCOPES="biz note"
POLL_S="${VQ_MACHINE_POLL_S:-600}"
# Runner autostart (set VQ_RUNNER_AUTOSTART=0 to switch off).
RUNNER_AUTOSTART="${VQ_RUNNER_AUTOSTART:-1}"
RUNNER_STOP_FILE="$HOME/.claude/notify/STOP_VERIFY"
RUNNER_SESSION="${VQ_RUNNER_TMUX_SESSION:-verify_auto}"
RUNNER_MIN_GAP_S="${VQ_RUNNER_AUTOSTART_MIN_GAP_S:-3600}"     # at most one start per hour
# At most 2 starts a day (was 6). Since 2026-12-05 (user decision) the runner may also start by day:
# the quota gate (runner.max_5h_pct / weekly limits) and the stop files are the only brakes. Set
# VQ_RUNNER_AUTOSTART_HOURS=22-8 to go back to night-only starts (Pro plan; docs/plans/pro_plan_budget_policy_2026-11-17.md).
RUNNER_MAX_PER_DAY="${VQ_RUNNER_AUTOSTART_MAX_PER_DAY:-2}"
RUNNER_AUTOSTART_HOURS="${VQ_RUNNER_AUTOSTART_HOURS-}"        # local START-END, empty (default) = any time

# shellcheck source=scripts/git_lock_lib.sh
. "$ROOT/scripts/git_lock_lib.sh"
# shellcheck source=scripts/ops_lib.sh
. "$ROOT/scripts/ops_lib.sh"

log() { printf '%s  %s\n' "$(date '+%m-%d %H:%M:%S')" "$*"; }

notify() {
  [ -x "$NOTIFY" ] || return 0
  local st=queued
  "$NOTIFY" "$1" >/dev/null 2>&1 && st=sent
  printf '%s  machine_daemon  %s %s\n' "$(date '+%m-%d %H:%M:%S')" "$st" "$1" >> "$HOME/.claude/notify/sent.log"
}

# notify_once KEY MSG: one message per problem until clear_problem KEY (a 10-min loop must not repeat it).
PROBLEMS=" "
notify_once() {
  case "$PROBLEMS" in *" $1 "*) return 0 ;; esac
  PROBLEMS="$PROBLEMS$1 "
  notify "$2"
}
clear_problem() { PROBLEMS="${PROBLEMS/ $1 / }"; }

# Start the verify runner when model work is waiting and no runner is alive.
# $1 = number of slots a model reviewer could claim now (status.machine.model_ready_slots).
# Guards: STOP_VERIFY file, an already running runner, a minimum gap and a daily cap (a runner that
# keeps dying must not be restarted forever - it also stops itself and notifies after repeated failures).
# 0 (true) when the local hour is inside "START-END" (END exclusive, wraps midnight) or the spec is empty.
in_hours() {
  local spec="$1" a b h
  [ -n "$spec" ] || return 0
  a=${spec%-*}; b=${spec#*-}; h=$((10#$(date +%H)))
  if [ "$a" -lt "$b" ]; then
    [ "$h" -ge "$a" ] && [ "$h" -lt "$b" ]
  else
    [ "$h" -ge "$a" ] || [ "$h" -lt "$b" ]
  fi
}

runner_autostart() {
  [ "$RUNNER_AUTOSTART" = "1" ] || return 0
  [ "${1:-0}" -gt 0 ] || return 0
  [ -e "$RUNNER_STOP_FILE" ] && return 0
  pgrep -f "$VERIFY_RUNNER_PROC_PATTERN" >/dev/null && return 0
  in_hours "$RUNNER_AUTOSTART_HOURS" || return 0
  command -v tmux >/dev/null || { log "tmux 없음 - 러너 자동 기동 불가"; return 0; }

  local state="$LOG_ROOT/runner_autostart.log" now last today count
  now=$(date +%s); today=$(date +%Y-%m-%d)
  last=$(tail -n 1 "$state" 2>/dev/null | awk '{print $1}')
  if [ -n "$last" ] && [ $(( now - last )) -lt "$RUNNER_MIN_GAP_S" ]; then
    return 0
  fi
  count=$(awk -v d="$today" '$2 == d' "$state" 2>/dev/null | wc -l | tr -d ' ')
  if [ "${count:-0}" -ge "$RUNNER_MAX_PER_DAY" ]; then
    log "러너 자동 기동 일일 한도(${RUNNER_MAX_PER_DAY}회) 도달 - 대기 슬롯 ${1}"
    return 0
  fi

  tmux kill-session -t "$RUNNER_SESSION" 2>/dev/null
  if tmux new-session -d -s "$RUNNER_SESSION" -c "$ROOT" "caffeinate -i scripts/verify_runner.sh"; then
    printf '%s %s %s slots=%s\n' "$now" "$today" "$(date '+%H:%M:%S')" "$1" >> "$state"
    log "검증 러너 자동 기동 (tmux $RUNNER_SESSION, 대기 슬롯 ${1})"
    notify "[verify 러너 자동 기동] 모델 검토 대기 슬롯 ${1}개 - tmux $RUNNER_SESSION"
  else
    log "검증 러너 자동 기동 실패 (tmux new-session)"
  fi
}

# The camp_run worktree never edits code, so a fast-forward always succeeds unless someone
# broke that rule — then the cycle is skipped instead of running old code against new data.
sync_code() {
  git fetch -q origin main || { log "git fetch 실패 - 이번 회차는 현재 코드로 진행"; return 0; }
  if ! git merge --ff-only -q origin/main; then
    clear_dead_lock      # a dead or briefly held index.lock is not "local changes" (scripts/git_lock_lib.sh)
    if ! git merge --ff-only -q origin/main; then
      # skip this cycle and try again: exiting left every scope unverified for 1.5 days (2026-12-24)
      log "ff-only 실패: 워크트리에 로컬 커밋/변경이 있다 - 이번 주기 건너뜀"
      notify_once sync "[machine_daemon 대기] camp_run 코드 동기화(ff-only) 실패 - 로컬 변경 확인 필요(풀리면 스스로 재개)"
      return 1
    fi
  fi
}

prune_logs() { find "$LOG_ROOT" -type f -mtime +30 -delete 2>/dev/null; }

# Everything runs inside main(): bash parses a function body completely before running it,
# so `git merge --ff-only` above can safely replace this very file mid-loop.
SELF="$ROOT/scripts/machine_daemon.sh"
code_sum() { cat "$SELF" "$ROOT/scripts/git_lock_lib.sh" "$ROOT/scripts/fix_lib.sh" "$ROOT/scripts/ops_lib.sh" | shasum | cut -d' ' -f1; }   # libraries included: a sourced file is read once at start
SELF_SUM="$(code_sum)"

main() {
  "${VQ[@]}" whoami | grep -q '"role": "verify"' || {
    log "이 워크트리의 DB 역할이 verify 가 아니다 - .env 의 DATABASE_URL 확인"; exit 1; }

  mkdir -p "$LOG_ROOT"
  log "기계 대조 데몬 시작 (workers=$WORKERS, poll=${POLL_S}s)"
  ops_runner_begin machine
  trap 'exit 130' INT
  trap 'ops_runner_exit machine $?' EXIT

  while :; do
    if [ -e "$STOP_FILE" ]; then
      log "STOP 파일 발견 - 정지 (재개하려면 파일 삭제 후 다시 실행)"
      exit 0
    fi

    if ! sync_code; then sleep "$POLL_S"; continue; fi
    clear_problem sync
    if [ "$(code_sum)" != "$SELF_SUM" ]; then
      log "데몬 스크립트가 갱신됨 - 새 버전으로 재시작"
      exec "$SELF" "$@"
    fi
    prune_logs
    # before runner_autostart below: the one-time switch-on releases STOP_VERIFY (ops_lib.sh)
    ops_supervise
    ops_maybe_start_verify

    day_dir="$LOG_ROOT/$(date '+%Y-%m-%d')"
    mkdir -p "$day_dir"
    stamp="$(date '+%H%M%S')"

    # no_fix conclusions of the fix side need no model: close them here too, or they pile up whenever the
    # verify runner is off (1,816 waited on 2026-12-26). A live runner does it itself between runs.
    if ! pgrep -f "$VERIFY_RUNNER_PROC_PATTERN" >/dev/null; then
      wr_out=$("${VQ[@]}" withdraw-released --json 2>>"$day_dir/withdraw_${stamp}.log" \
        | jq -c '{withdrawn: (.withdrawn | length), passed: (.passed_filings | length)}' 2>/dev/null)
      log "no_fix withdraw: ${wr_out:-실패(로그 확인)}"
    fi

    # Source storage (NAS / SD) down: nothing can be compared, so do not start any pass.
    if ! src_out=$("${VQ[@]}" source-check 2>&1); then
      log "원문 저장소 연결 안 됨 - 대조 건너뜀: ${src_out}"
      notify_once storage "[machine_daemon 대기] 원문 저장소(NAS) 연결 안 됨 - 연결되면 스스로 재개"
      sleep "$POLL_S"
      continue
    fi
    clear_problem storage

    recheck_out=$(VQ_ACTOR=camp_run:machine "${VQ[@]}" machine recheck 2>>"$day_dir/recheck_${stamp}.log")
    log "recheck: ${recheck_out:-처리 없음}"

    # Table scopes (biz / note): verify the fix side's 'fixed' issues first, like the report one.
    # `scope recheck` only previews unless --apply is given.
    for sc in $SCOPES; do
      sr_out=$(VQ_ACTOR=camp_run:machine "${VQ[@]}" scope recheck --scope "$sc" --apply 2>>"$day_dir/scope_recheck_${sc}_${stamp}.log" | tr -d '\n ')
      log "scope $sc recheck: ${sr_out:-처리 없음}"
    done

    st_json=$("${VQ[@]}" status --json)
    n=$(printf '%s' "$st_json" | jq -r '.machine.unchecked_pending_filings // 0')
    # Waiting model work = report slots + biz/note slots (the runner takes report first, then the scopes).
    ready=$(printf '%s' "$st_json" | jq -r '(.machine.model_ready_slots // 0) + ((.machine.scope_model_ready_slots // {}) | add // 0)')
    runner_autostart "$ready"
    n_scope=$(printf '%s' "$st_json" | jq -r '(.machine.scope_unchecked_pending_filings // {}) | add // 0')
    if [ "${n:-0}" -eq 0 ] && [ "${n_scope:-0}" -eq 0 ]; then
      log "미대조 pending 필링 없음 - ${POLL_S}s 후 재확인"
      sleep "$POLL_S"
      continue
    fi

    if [ "${n:-0}" -gt 0 ]; then
      log "미대조 pending 필링 ${n}건 - 워커 ${WORKERS}개 기동"
      pids=()
      for i in $(seq 1 "$WORKERS"); do
        VQ_ACTOR=camp_run:machine "${VQ[@]}" machine run \
          > "$day_dir/machine_${i}_${stamp}.log" 2>&1 &
        pids+=("$!")
      done
      for pid in "${pids[@]}"; do wait "$pid"; done
    fi

    # Table scopes: one wave per scope, sharded by receipt number (no claim loop in scope run).
    for sc in $SCOPES; do
      ns=$(printf '%s' "$st_json" | jq -r --arg sc "$sc" '.machine.scope_unchecked_pending_filings[$sc] // 0')
      [ "${ns:-0}" -gt 0 ] || continue
      log "scope $sc 미대조 pending 필링 ${ns}건 - 워커 ${SCOPE_WORKERS}개 기동"
      pids=()
      for i in $(seq 0 $(( SCOPE_WORKERS - 1 ))); do
        VQ_ACTOR=camp_run:machine "${VQ[@]}" scope run --scope "$sc" --shard "$i/$SCOPE_WORKERS" \
          > "$day_dir/scope_${sc}_${i}_${stamp}.log" 2>&1 &
        pids+=("$!")
      done
      for pid in "${pids[@]}"; do wait "$pid"; done
      # Mismatches become issues only through register-all (neither scope pass registers them itself).
      ra_out=$(VQ_ACTOR=camp_run:machine "${VQ[@]}" scope register-all --scope "$sc" --apply 2>>"$day_dir/scope_register_${sc}_${stamp}.log" | tr -d '\n ')
      log "scope $sc register-all: ${ra_out:-처리 없음}"
    done
    log "워커 전부 종료 - ${POLL_S}s 후 재확인"
    sleep "$POLL_S"
  done
}

main "$@"
exit $?
