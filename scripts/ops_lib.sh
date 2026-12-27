#!/bin/bash
# Continuity of the unattended operation (sourced, never executed): why a runner stopped, restarting the ones that died,
# and the one-time switch-on of the verify runner when the note queue is finished.
#
# Three kinds of stop (docs/verification/WORKFLOW.md section 5-0c):
#   user  : a STOP_<X> file not starting with "auto" (touch, ops_ctl stop) or Ctrl-C. Never undone by automation.
#   auto  : the runner stopped itself for safety (exit 1-7) or wrote "auto: ..." into the stop file. Not restarted:
#           it would stop again for the same reason; a person or a fix is needed.
#   crash : the run marker is there but no process. Restarted, at most OPS_RESTART_MAX times an hour, then one message.

OPS_STOP_DIR="${OPS_STOP_DIR:-$HOME/.claude/notify}"
OPS_STATE_DIR="${OPS_STATE_DIR:-$OPS_STOP_DIR/ops_state}"
OPS_MAIN_REPO="${TJ_MAIN_REPO:-/Users/taejin/Project/tj_finance}"
OPS_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OPS_CTL="${OPS_CTL:-$OPS_LIB_DIR/ops_ctl.sh}"
OPS_PY="${VQ_PYTHON:-$OPS_MAIN_REPO/.venv/bin/python}"
OPS_NOTIFY="${NOTIFY:-$HOME/.claude/notify/telegram.sh}"
OPS_RESTART_MAX="${OPS_RESTART_MAX:-3}"
OPS_RUNNERS="fix reload verify machine"
[ -n "${RELOAD_PROC_PATTERN:-}" ] || . "$OPS_LIB_DIR/fix_lib.sh"

ops_stopfile() {
  case "$1" in fix) echo STOP_FIX ;; reload) echo STOP_RELOAD ;; verify) echo STOP_VERIFY ;; machine) echo STOP_MACHINE ;; esac
}
ops_pattern() {
  case "$1" in
    fix) echo "$FIX_RUNNER_PROC_PATTERN" ;; reload) echo "$RELOAD_WORKER_PROC_PATTERN" ;;
    verify) echo "$VERIFY_RUNNER_PROC_PATTERN" ;; machine) echo "$MACHINE_DAEMON_PROC_PATTERN" ;;
  esac
}
# -a: macOS pgrep drops its own ancestors by default, so a runner looked dead to itself and to anything it started.
ops_alive() { pgrep -af "$(ops_pattern "$1")" >/dev/null 2>&1; }

ops_notify() {
  [ -x "$OPS_NOTIFY" ] || return 0
  local st=queued
  "$OPS_NOTIFY" "$1" >/dev/null 2>&1 && st=sent
  mkdir -p "$OPS_STOP_DIR"
  printf '%s  ops       %s %s\n' "$(date '+%m-%d %H:%M:%S')" "$st" "$1" >> "$OPS_STOP_DIR/sent.log"
}

# ---- stop records --------------------------------------------------------------------------------------------

ops_record() {  # NAME KIND REASON
  mkdir -p "$OPS_STATE_DIR"
  printf '%s %s %s\n' "$(date '+%F %T')" "$2" "$3" > "$OPS_STATE_DIR/last_stop_$1"
  printf '%s %s %s %s\n' "$(date '+%F %T')" "$1" "$2" "$3" >> "$OPS_STATE_DIR/stops.log"
}

ops_runner_begin() { mkdir -p "$OPS_STATE_DIR"; date '+%F %T' > "$OPS_STATE_DIR/run_$1"; rm -f "$OPS_STATE_DIR/last_stop_$1"; }

# stopfile_kind NAME -> user | auto | "" (no stop file)
ops_stopfile_kind() {
  local f
  f="$OPS_STOP_DIR/$(ops_stopfile "$1")"
  [ -e "$f" ] || return 0
  case "$(head -c 4 "$f" 2>/dev/null)" in auto) echo auto ;; *) echo user ;; esac
}

# ops_runner_exit NAME RC (EXIT trap of the runner). A signal or an unknown code keeps the run marker: that is a crash.
ops_runner_exit() {
  local name="$1" rc="$2" kind
  case "$rc" in
    0)   kind="$(ops_stopfile_kind "$name")"; ops_record "$name" "${kind:-end}" "rc=0" ;;
    130) ops_record "$name" user "Ctrl-C" ;;
    [1-7]) ops_record "$name" auto "rc=$rc" ;;
    *)   ops_record "$name" crash "rc=$rc"; return 0 ;;
  esac
  rm -f "$OPS_STATE_DIR/run_$name"
}

# ops_down_kind NAME -> why a runner that is not running is down
ops_down_kind() {
  local k
  k="$(ops_stopfile_kind "$1")"
  if [ -n "$k" ]; then echo "$k"; return 0; fi
  if [ -e "$OPS_STATE_DIR/run_$1" ]; then echo crash; return 0; fi
  k="$(cut -d' ' -f3 "$OPS_STATE_DIR/last_stop_$1" 2>/dev/null)"
  echo "${k:-unknown}"
}

# ---- restart of crashed runners ------------------------------------------------------------------------------

# ops_restart_allowed NAME -> 0 when fewer than OPS_RESTART_MAX restarts happened in the last hour
ops_restart_allowed() {
  local f="$OPS_STATE_DIR/restarts_$1" n=0 min
  min=$(( $(date +%s) - 3600 ))
  [ -e "$f" ] && n="$(awk -v m="$min" '$1 >= m' "$f" | wc -l | tr -d ' ')"
  [ "$n" -lt "$OPS_RESTART_MAX" ]
}

ops_supervise() {
  local n lock="$OPS_STATE_DIR/supervise.lock" alerted
  mkdir -p "$OPS_STATE_DIR"
  # every runner loop calls this: one at a time (a lock left by a killed caller expires after 5 minutes)
  if ! mkdir "$lock" 2>/dev/null; then
    [ -n "$(find "$lock" -maxdepth 0 -mmin +5 2>/dev/null)" ] || return 0
    rmdir "$lock" 2>/dev/null; mkdir "$lock" 2>/dev/null || return 0
  fi
  for n in $OPS_RUNNERS; do
    [ -e "$OPS_STATE_DIR/run_$n" ] || continue
    ops_alive "$n" && continue
    [ -e "$OPS_STOP_DIR/$(ops_stopfile "$n")" ] && continue
    if ! ops_restart_allowed "$n"; then
      alerted="$OPS_STATE_DIR/alerted_$n"
      if [ -z "$(find "$alerted" -mmin -60 2>/dev/null)" ]; then
        touch "$alerted"
        ops_notify "[ops] $n 러너가 1시간에 ${OPS_RESTART_MAX}회 넘게 죽어 재기동을 멈춤 - 로그 확인 필요"
      fi
      continue
    fi
    date +%s >> "$OPS_STATE_DIR/restarts_$n"
    ops_record "$n" restart "비정상 종료 - 재기동"
    bash "$OPS_CTL" start "$n" >> "$OPS_STATE_DIR/restart.log" 2>&1 || ops_notify "[ops] $n 러너 재기동 실패 - restart.log 확인"
  done
  rmdir "$lock" 2>/dev/null
  return 0
}

# ---- DB state ------------------------------------------------------------------------------------------------

# ops_state_json -> read-only JSON of fin2/verification/ops_report.py; OPS_STATE_CMD replaces it (tests)
ops_state_json() {
  if [ -n "${OPS_STATE_CMD:-}" ]; then bash -c "$OPS_STATE_CMD"; return; fi
  (cd "$OPS_LIB_DIR/.." && "$OPS_PY" scripts/vq.py ops-state --json 2>/dev/null)
}

# ---- one-time switch-on of the verify runner -----------------------------------------------------------------

ops_mtime() { if [ -e "$1" ]; then stat -f %m "$1" 2>/dev/null || stat -c %Y "$1"; else echo none; fi; }

# The user approved (order 0006, 2026-12-27) releasing the STOP_VERIFY that existed then, once, when the note queue is
# finished. A stop file made or renewed after that is a new user stop and stays.
ops_maybe_start_verify() {
  local done_f="$OPS_STATE_DIR/verify_switched" armed="$OPS_STATE_DIR/verify_armed" stop="$OPS_STOP_DIR/STOP_VERIFY" st
  [ -e "$done_f" ] && return 0
  mkdir -p "$OPS_STATE_DIR"
  [ -e "$armed" ] || ops_mtime "$stop" > "$armed"
  st="$(ops_state_json)" || return 0
  [ "$(jq -r '.note.done' <<<"$st" 2>/dev/null)" = true ] || return 0
  if [ -e "$stop" ] && [ "$(ops_mtime "$stop")" != "$(cat "$armed")" ]; then
    date '+%F %T skipped: new user stop' > "$done_f"
    ops_notify "[ops] 주석 수정 완료 기준 충족. STOP_VERIFY 가 새로 만들어져 있어 verify 는 켜지 않음"
    return 0
  fi
  date '+%F %T switched' > "$done_f"      # written first: a failed start is reported, never retried in a loop
  rm -f "$stop"
  if bash "$OPS_CTL" start verify >> "$OPS_STATE_DIR/restart.log" 2>&1; then
    ops_notify "[ops] 주석 수정 완료 기준 충족(대기 묶음 0, fixing 0, 재적재 0) - verify 러너를 켬"
  else
    ops_notify "[ops] 주석 수정 완료 기준 충족 - verify 러너 기동 실패, restart.log 확인"
  fi
}
