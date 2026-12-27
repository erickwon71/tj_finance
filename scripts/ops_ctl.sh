#!/bin/bash
# The only command of the operations session (tmux `ops_duet`, Remote Control name "tj-runner-ops") that Claude Duet talks to.
#   scripts/ops_ctl.sh health                         one line per runner + problems (one read-only DB query)
#   scripts/ops_ctl.sh selftest                       simulated checks of stop/restart/switch/health (no DB, no message)
#   scripts/ops_ctl.sh status                         the full screen of ops_status.sh
#   scripts/ops_ctl.sh start  fix|reload|verify|machine
#   scripts/ops_ctl.sh stop   fix|reload|verify|machine   graceful: the running job finishes first
#   scripts/ops_ctl.sh log    fix|reload|verify|machine [LINES]
#   scripts/ops_ctl.sh last                           what the last fix session reported
#   scripts/ops_ctl.sh orders [NAME]                  work orders by state, or the text of one
#   scripts/ops_ctl.sh order  TITLE BODY [sonnet|opus]    new work order for the fix runner
# It never kills a process, never types into a tmux window, never writes the database and never answers a decision.
# Docs: docs/verification/WORKFLOW.md section 5-2
set -uo pipefail

MAIN_REPO="${TJ_MAIN_REPO:-/Users/taejin/Project/tj_finance}"
WT="$MAIN_REPO/.claude/worktrees"
STOP_DIR="${OPS_STOP_DIR:-$HOME/.claude/notify}"
MIN_FREE_GB="${VQ_MIN_FREE_GB:-50}"
# shellcheck source=scripts/fix_lib.sh
. "$(cd "$(dirname "$0")" && pwd)/fix_lib.sh"
# shellcheck source=scripts/ops_lib.sh
. "$(cd "$(dirname "$0")" && pwd)/ops_lib.sh"

die() { echo "오류: $*"; exit 2; }

# runner NAME -> sets SESSION, DIR, SCRIPT, STOP, LOG
runner() {
  case "$1" in
    fix)     SESSION=fix_runner;     DIR="$WT/camp_err_review"; SCRIPT=fix_runner.sh;     STOP=STOP_FIX;     LOG=logs/fix_runner/console.log ;;
    reload)  SESSION=fix_reload;     DIR="$WT/camp_reload";     SCRIPT=reload_worker.sh;  STOP=STOP_RELOAD;  LOG=logs/reload_worker/console.log ;;
    verify)  SESSION=verify;         DIR="$WT/camp_run";        SCRIPT=verify_runner.sh;  STOP=STOP_VERIFY;  LOG=logs/verify_runner/runner.out ;;
    machine) SESSION=verify_machine; DIR="$WT/camp_run";        SCRIPT=machine_daemon.sh; STOP=STOP_MACHINE; LOG=logs/machine_daemon.log ;;
    *) die "러너 이름은 fix, reload, verify, machine 중 하나" ;;
  esac
}
alive() { pgrep -af "^(/bin/)?bash (.*/)?scripts/$SCRIPT" >/dev/null 2>&1; }   # -a: ancestors count too (ops_lib.sh)
state() {
  if alive; then [ -e "$STOP_DIR/$STOP" ] && echo "정지 예약(진행 중인 일 끝나면 멈춤)" || echo "실행 중"
  else [ -e "$STOP_DIR/$STOP" ] && echo "정지(정지 파일 있음)" || echo "꺼짐(정지 파일 없음)"; fi
}

cmd_start() {
  runner "$1"
  [ -x "$DIR/scripts/$SCRIPT" ] || die "$DIR/scripts/$SCRIPT 가 없다"
  if [ -e "$STOP_DIR/$STOP" ]; then
    echo "정지 파일 $STOP 삭제($(stat -f '%Sm' -t '%m-%d %H:%M' "$STOP_DIR/$STOP" 2>/dev/null) 에 만들어진 것)"
    rm -f "$STOP_DIR/$STOP"
  fi
  if alive; then echo "$1: 이미 실행 중 - 계속 돈다"; return 0; fi
  mkdir -p "$DIR/$(dirname "$LOG")"
  local run="caffeinate -i scripts/$SCRIPT 2>&1 | tee -a $LOG; exec zsh"
  if tmux has-session -t "=$SESSION" 2>/dev/null; then
    case "$(tmux list-panes -t "=$SESSION" -F '#{pane_current_command}' | head -1)" in
      zsh|bash|-zsh) tmux respawn-pane -k -t "=$SESSION:" -c "$DIR" "$run" ;;       # our own window, idle after the last run
      *) die "tmux 세션 $SESSION 에서 다른 프로그램이 돌고 있다 - 손대지 않음" ;;
    esac
  else
    tmux new-session -d -s "$SESSION" -c "$DIR" "$run"
  fi || die "tmux 기동 실패"
  sleep "${OPS_START_WAIT:-6}"
  echo "$1: $(state) (tmux attach -t $SESSION)"
  if [ -f "$DIR/$LOG" ]; then tail -2 "$DIR/$LOG" | cut -c1-200; fi
}

cmd_stop() { runner "$1"; printf 'user %s\n' "$(date '+%F %T')" > "$STOP_DIR/$STOP"; echo "$1: $(state)"; }

cmd_log() {
  runner "$1"; local n="${2:-20}"
  [[ "$n" =~ ^[0-9]+$ ]] || die "줄 수는 숫자"
  [ "$n" -gt 200 ] && n=200
  if [ -f "$DIR/$LOG" ]; then tail -n "$n" "$DIR/$LOG" | cut -c1-400; else echo "(로그 없음: $DIR/$LOG)"; fi
}

cmd_last() {
  local f
  f="$(ls -t "$WT"/camp_err_review/logs/fix_runner/2*/*.json 2>/dev/null | while read -r x; do [ -s "$x" ] && { echo "$x"; break; }; done)"
  [ -n "$f" ] || { echo "(기록 없음)"; return 0; }
  echo "$(basename "$(dirname "$f")") $(basename "$f")"; jq -r '.result // "(결과 글 없음)"' "$f" 2>/dev/null | head -c 6000; echo
}

cmd_orders() {
  local s f
  if [ -n "${1:-}" ]; then
    [[ "$1" =~ ^[0-9A-Za-z_.-]+$ ]] || die "지시서 이름이 아니다"
    for s in pending running "done" blocked; do for f in "$FIX_ORDERS_DIR/$s/${1%.md}"*.md; do [ -e "$f" ] && { echo "[$s] $(basename "$f")"; head -c 8000 "$f"; return 0; }; done; done
    die "그런 지시서가 없다: $1"
  fi
  for s in running pending blocked "done"; do
    for f in "$FIX_ORDERS_DIR/$s"/*.md; do [ -e "$f" ] && echo "[$s] $(basename "$f" .md) - $(order_field "$f" title)"; done
  done
}

cmd_order() {
  local title body model="${3:-sonnet}" f
  title="$(printf '%s' "${1:-}" | tr '\r\n' '  ' | cut -c1-120)"; body="${2:-}"
  [ -n "$title" ] && [ "${#body}" -ge 20 ] || die "제목과 본문(20자 이상)이 필요하다"
  case "$model" in sonnet|opus) ;; *) die "모델은 sonnet 또는 opus" ;; esac
  mkdir -p "$FIX_ORDERS_DIR/pending"
  f="$FIX_ORDERS_DIR/pending/$(next_order_number)_ops.md"
  printf -- '---\ntitle: %s\nmodel: %s\norigin: ops\n---\n\n%s\n' "$title" "$model" "$body" > "$f"
  echo "지시서 등록: $(basename "$f") (model=$model). fix 러너가 다음 회차에 집는다."
}

cmd_health() {
  local r p=() free n waiting st work line
  if ! st="$(ops_state_json)" || ! jq -e . >/dev/null 2>&1 <<<"$st"; then st=""; p+=("DB 상태 조회 실패: 남은 일·배치 점검 못 함"); fi
  for r in fix reload verify machine; do runner "$r"; echo "$r: $(state)"
    if alive; then
      [ -e "$STOP_DIR/$STOP" ] && p+=("$r 러너 정지 예약($(ops_stopfile_kind "$r") 정지)")
      continue
    fi
    if [ ! -e "$STOP_DIR/$STOP" ] && [ "$r" != verify ]; then p+=("$r 러너가 정지 파일 없이 꺼져 있다(오류로 멈췄거나 재부팅됨): log $r 확인"); fi
    work="$(jq -r --arg r "$r" '.work[$r] // 0' <<<"${st:-null}" 2>/dev/null)"
    [ "${work:-0}" -gt 0 ] && p+=("$r 러너가 일이 남은 채 꺼져 있다(남은 ${work}건, 정지 종류 $(ops_down_kind "$r"))")
  done
  if [ -n "$st" ]; then
    while IFS= read -r line; do [ -n "$line" ] && p+=("$line"); done <<<"$(jq -r '.stale_batches[]? | "배치 \(.batch_id)[\(.scope)] \(.status) 상태로 2시간 넘게 마무리 안 됨(\(.since) 부터)"' <<<"$st")"
  fi
  n="$(ls "$FIX_ORDERS_DIR"/blocked/*.md 2>/dev/null | wc -l | tr -d ' ')"; [ "$n" -gt 0 ] && p+=("막힌 지시서 ${n}건: orders 로 확인")
  free="$(df -g /opt/homebrew/var 2>/dev/null | awk 'NR==2 {print $4}')"
  if [ -n "$free" ] && [ "$free" -lt "$MIN_FREE_GB" ]; then p+=("디스크 여유 ${free}GB (<${MIN_FREE_GB}GB)"); fi
  runner fix; echo "마지막 fix: $(command grep -a 'job ' "$DIR/$LOG" 2>/dev/null | tail -1 | cut -c1-260)"
  waiting="$(ls "$FIX_ORDERS_DIR"/pending/*.md 2>/dev/null | wc -l | tr -d ' ')"; echo "대기 지시서: ${waiting}건 · 디스크 여유 ${free:-?}GB"
  if [ "${#p[@]}" -eq 0 ]; then echo "문제: 없음"; else printf '문제: %s\n' "${p[@]}"; fi
}

cmd_selftest() {
  cd "$(cd "$(dirname "$0")/.." && pwd)" || exit 1
  exec "$OPS_PY" -m pytest -q -p no:cacheprovider tests/test_ops_continuity.py tests/test_ops_ctl.py
}

case "${1:-}" in
  health) cmd_health ;;
  selftest) cmd_selftest ;;
  status) exec "$MAIN_REPO/scripts/ops_status.sh" ;;
  start|stop) [ -n "${2:-}" ] || die "러너 이름이 필요하다"; "cmd_$1" "$2" ;;
  log)    [ -n "${2:-}" ] || die "러너 이름이 필요하다"; cmd_log "$2" "${3:-}" ;;
  last)   cmd_last ;;
  orders) cmd_orders "${2:-}" ;;
  order)  cmd_order "${2:-}" "${3:-}" "${4:-}" ;;
  *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
