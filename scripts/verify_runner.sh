#!/bin/bash
# Verification runner: one fresh `claude -p` per slot, forever, until stopped.
#
# Why a loop outside Claude: a long interactive session accumulates context, gets
# autocompacted and loses the rules (the 8-scope full-comparison shortcut recurred 3x).
# Here every run starts empty and all state is in the DB, so nothing is lost between runs.
#
# Run it in the verify worktree (camp_run), inside tmux:
#   caffeinate -i scripts/verify_runner.sh
# Stop it gracefully (finishes the current slot first):
#   touch ~/.claude/notify/STOP_VERIFY
#
# Design: docs/plans/verification_schema_two_worktree_design_2026-09-24.md section 2.5
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VQ_PYTHON:-/Users/taejin/Project/tj_finance/.venv/bin/python}"
VQ=("$PY" scripts/vq.py)
STOP_FILE="$HOME/.claude/notify/STOP_VERIFY"
NOTIFY="$HOME/.claude/notify/telegram.sh"
PROMPT_FILE="$ROOT/docs/verification/verify_prompt.md"
# Table scopes (note / biz): model audit, no-source and machine-error filings. report_lines slots are
# always claimed first (user decision 2026-10-27: report_lines before note/biz); the scopes are tried
# in this order only when no report slot is left.
PROMPT_FILE_SCOPE="$ROOT/docs/verification/verify_prompt_scope.md"
PROMPT_FILE_GROUP="$ROOT/docs/verification/verify_prompt_group.md"   # added when one session takes several slots
SCOPES=(biz note)
LOG_ROOT="$ROOT/logs/verify_runner"
RUN_TIMEOUT="${VQ_RUN_TIMEOUT:-2700}"          # 45 min per slot
# 120 -> 60 on 2026-11-17 (Pro plan from 11-18): one long run takes a large share of the Pro
# 5-hour window. A run cut at 60 turns ends `incomplete` and the slot is tried again later.
MAX_TURNS="${VQ_MAX_TURNS:-60}"
# Model/effort per slot: scripts/runner_models.json (2026-10-09 A/B for the current assignment,
# docs/verification/model_parity_2026-10-09.md). VQ_FINDING_MODEL / VQ_FULL_MODEL override the file,
# VQ_MODEL forces one model for every slot.
FORCE_MODEL="${VQ_MODEL:-}"
FINDING_MODEL="${VQ_FINDING_MODEL:-}"
FULL_MODEL="${VQ_FULL_MODEL:-}"
MODEL="${FORCE_MODEL:-auto}"
PAUSE="${VQ_PAUSE:-30}"
MIN_FREE_GB="${VQ_MIN_FREE_GB:-50}"
# Extra claude flags for the pilot (e.g. the Chrome integration switch), space separated.
read -r -a EXTRA_ARGS <<< "${VQ_CLAUDE_ARGS:-}"

# Enforced with --permission-mode dontAsk: anything not listed here is denied outright.
# (The user's global defaultMode is "auto", which would otherwise approve arbitrary Bash -
# seen in the first pilot run.) Absolute paths in permission rules need a leading "//".
ALLOWED_TOOLS=(
  "Read" "Grep" "Glob"
  "Bash($PY scripts/vq.py:*)"
  "Write(/$LOG_ROOT/**)"
  "mcp__claude-in-chrome__*"
)
DISALLOWED_TOOLS=("Edit" "NotebookEdit" "Bash(git:*)" "Bash(python3:*)" "Bash(psql:*)")

# shellcheck source=scripts/git_lock_lib.sh
. "$ROOT/scripts/git_lock_lib.sh"
# shellcheck source=scripts/ops_lib.sh
. "$ROOT/scripts/ops_lib.sh"

log() { printf '%s  %s\n' "$(date '+%m-%d %H:%M:%S')" "$*"; }

notify() {
  [ -x "$NOTIFY" ] || return 0
  local st=queued
  "$NOTIFY" "$1" >/dev/null 2>&1 && st=sent
  printf '%s  runner    %s %s\n' "$(date '+%m-%d %H:%M:%S')" "$st" "$1" >> "$HOME/.claude/notify/sent.log"
}

# The verify worktree never edits code, so a fast-forward always succeeds unless someone
# broke that rule - then stop instead of running old code against new data.
sync_code() {
  git fetch -q origin main || { log "git fetch 실패 - 이번 회차는 현재 코드로 진행"; return 0; }
  if ! git merge --ff-only -q origin/main; then
    clear_dead_lock      # a dead or briefly held index.lock is not "local changes" (scripts/git_lock_lib.sh)
    if ! git merge --ff-only -q origin/main; then
      log "ff-only 실패: 워크트리에 로컬 커밋/변경이 있다 - 러너 정지"
      notify "[verify 러너 정지] camp_run 코드 동기화(ff-only) 실패 - 로컬 변경 또는 git 락 확인 필요"
      exit 3
    fi
  fi
}

free_gb() { df -g /opt/homebrew/var 2>/dev/null | awk 'NR==2 {print $4}'; }

prune_logs() { find "$LOG_ROOT" -type f -mtime +30 -delete 2>/dev/null; }

# Close leftover DART tabs after every run. Each `claude -p` gets its own tab group and cannot
# see earlier ones, a run cut off by max-turns/timeout never closes its tab, and the model also
# opens OTHER periods of the same company for comparison - so a per-slot list misses tabs
# (observed 2026-09-25: 4 tabs of finished 고려아연/한국전력 slots left open, none logged).
# Rule: list every DART tab, and close those whose rcpNo is a campaign filing of a slot that is
# not in progress right now (`vq.py stale-tabs`). DART tabs for non-campaign filings - the
# user's own browsing - are never touched.
# The Claude-in-Chrome extension was also installed in Brave, and runner sessions opened 30 DART
# + 10 blank tabs there (2026-10-17) that a Chrome-only sweep never saw. The extension is removed
# from Brave now (user decision), so only Chrome is swept; add a browser here if one returns.
# Every sweep below visits each browser in BROWSERS. Each AppleScript takes the browser name
# as its first argument; `using terms from` is needed because `tab i of w` does not compile
# against a variable application name (`tab` parses as the tab character).
BROWSERS=("Google Chrome")

read -r -d '' AS_LIST_DART <<'OSA'
on run argv
  set appName to item 1 of argv
  set out to ""
  if application appName is not running then return out
  using terms from application "Google Chrome"
  tell application appName
    repeat with w in windows
      repeat with i from 1 to (count of tabs of w)
        set u to URL of tab i of w
        if u contains "dart.fss.or.kr" and u contains "rcpNo=" then
          set AppleScript's text item delimiters to "rcpNo="
          set r to text 1 thru 14 of (text item 2 of u)
          set AppleScript's text item delimiters to ""
          set out to out & r & " "
        end if
      end repeat
    end repeat
  end tell
  end using terms from
  return out
end run
OSA

read -r -d '' AS_CLOSE_RCEPTS <<'OSA'
on run argv
  set appName to item 1 of argv
  set n to 0
  if application appName is not running then return n
  using terms from application "Google Chrome"
  tell application appName
    repeat with w in windows
      repeat with i from (count of tabs of w) to 1 by -1
        set u to URL of tab i of w
        repeat with r in (items 2 thru -1 of argv)
          if u contains ("rcpNo=" & (contents of r as text)) then
            close tab i of w
            set n to n + 1
            exit repeat
          end if
        end repeat
      end repeat
    end repeat
  end tell
  end using terms from
  return n
end run
OSA

read -r -d '' AS_CLOSE_BLANK <<'OSA'
on run argv
  set appName to item 1 of argv
  set n to 0
  if application appName is not running then return n
  using terms from application "Google Chrome"
  tell application appName
    repeat with w in windows
      repeat with i from (count of tabs of w) to 1 by -1
        if (count of tabs of w) > 1 and (URL of tab i of w) is "chrome://newtab/" then
          close tab i of w
          set n to n + 1
        end if
      end repeat
    end repeat
  end tell
  end using terms from
  return n
end run
OSA

dart_tab_rcepts() {
  local app
  for app in "${BROWSERS[@]}"; do
    osascript -e "$AS_LIST_DART" "$app" 2>/dev/null
  done
}

close_slot_tabs() {  # $1 = slot just finished (kept for the log line; the sweep is global)
  local open stale app n total=0
  open=$(dart_tab_rcepts) || open=""
  [ -n "${open// /}" ] || return 0
  # shellcheck disable=SC2086
  stale=$("${VQ[@]}" stale-tabs $open 2>/dev/null) || stale=""
  [ -n "${stale// /}" ] || return 0
  for app in "${BROWSERS[@]}"; do
    # shellcheck disable=SC2086
    n=$(osascript -e "$AS_CLOSE_RCEPTS" "$app" $stale 2>/dev/null) || { log "탭 정리 실패($app 자동화 권한 확인)"; continue; }
    total=$((total + ${n:-0}))
  done
  echo "$total"
}

# Every `claude -p` session that drives a browser leaves a blank "New tab" behind (14 in Chrome
# and 10 in Brave by 2026-10-17). The runner is the only user while no run is in progress, so
# after each run blank tabs are closed - never the last tab of a window, never a tab with content.
close_blank_tabs() {
  local app n total=0
  for app in "${BROWSERS[@]}"; do
    n=$(osascript -e "$AS_CLOSE_BLANK" "$app" 2>/dev/null) || continue
    total=$((total + ${n:-0}))
  done
  echo "$total"
}

# Snapshot-diff cleanup (2026-12-02): every tab that did not exist before a run is closed after it,
# whatever its URL. The model opens comparison filings that are not campaign filings, and those were
# never closed by the rcpNo sweep above, nor by the blank-tab rule (only exact chrome://newtab/).
# Tab ids are stable while Chrome keeps running; a Chrome restart changes them all, so the cleanup
# is skipped when the main Chrome PID differs from the one seen at the snapshot.
read -r -d '' AS_TAB_IDS <<'OSA'
on run argv
  set appName to item 1 of argv
  set out to ""
  if application appName is not running then return out
  using terms from application "Google Chrome"
  tell application appName
    repeat with w in windows
      repeat with t in tabs of w
        set out to out & (id of t as text) & " "
      end repeat
    end repeat
  end tell
  end using terms from
  return out
end run
OSA

# argv: app name, then "0" and every tab id that existed before the run (the "0" keeps the list non-empty).
read -r -d '' AS_CLOSE_NEW_TABS <<'OSA'
on run argv
  set appName to item 1 of argv
  set known to items 2 thru -1 of argv
  set n to 0
  if application appName is not running then return n
  using terms from application "Google Chrome"
  tell application appName
    repeat with w in windows
      repeat with i from (count of tabs of w) to 1 by -1
        try
          set t to tab i of w
          if ((id of t) as text) is not in known then
            close t
            set n to n + 1
          end if
        end try
      end repeat
    end repeat
  end tell
  end using terms from
  return n
end run
OSA

# Prints "<chrome main pid>|<tab ids>" before a run; empty when Chrome is not running.
snapshot_tabs() {
  local pid ids
  pid=$(pgrep -o -x "Google Chrome" 2>/dev/null | head -1)
  [ -n "$pid" ] || { printf ''; return 0; }
  ids=$(osascript -e "$AS_TAB_IDS" "Google Chrome" 2>/dev/null) || ids=""
  [ -n "${ids// /}" ] || { printf ''; return 0; }
  printf '%s|%s' "$pid" "$ids"
}

# $1 = snapshot from snapshot_tabs. Closes tabs that were not in the snapshot; prints the count.
close_new_tabs() {
  local snap="$1" pid ids now_pid n
  pid="${snap%%|*}"; ids="${snap#*|}"
  [ -n "$pid" ] && [ -n "${ids// /}" ] || { echo 0; return 0; }
  now_pid=$(pgrep -o -x "Google Chrome" 2>/dev/null | head -1)
  if [ "$now_pid" != "$pid" ]; then
    # stderr: stdout carries the count back to the caller's $(...)
    log "크롬 재시작 감지(pid $pid -> ${now_pid:-없음}) - 새 탭 정리 건너뜀" >&2
    echo 0; return 0
  fi
  # shellcheck disable=SC2086
  n=$(osascript -e "$AS_CLOSE_NEW_TABS" "Google Chrome" 0 $ids 2>/dev/null) || n=0
  echo "${n:-0}"
}

# macOS has no coreutils `timeout`. perl's alarm survives exec, so the claude process
# itself gets SIGALRM at the deadline - no watchdog subshell, no orphaned sleep.
# ${EXTRA_ARGS[@]+...}: an empty array is "unbound" under `set -u` in bash 3.2.
run_claude() {  # $1 = prompt, $2 = log file; returns claude's exit code (124 on timeout)
  perl -e 'alarm shift; exec @ARGV' "${SLOT_TIMEOUT:-$RUN_TIMEOUT}" \
    claude -p "$1" --output-format json --max-turns "$((MAX_TURNS * ${#slots[@]}))" --model "$MODEL" ${EFFORT:+--effort "$EFFORT"} \
    --chrome --permission-mode dontAsk \
    --allowedTools "${ALLOWED_TOOLS[@]}" --disallowedTools "${DISALLOWED_TOOLS[@]}" \
    ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"} \
    > "$2" 2>"$2.err"
  local rc=$?
  [ "$rc" -eq 142 ] && rc=124
  return "$rc"
}

# Everything runs inside main(): bash parses a function body completely before running it,
# so the `git merge --ff-only` below can safely replace this very file mid-loop (a plain
# top-level script is read incrementally and would execute the new bytes at an old offset).
SELF="$ROOT/scripts/verify_runner.sh"
code_sum() { cat "$SELF" "$ROOT/scripts/git_lock_lib.sh" "$ROOT/scripts/fix_lib.sh" "$ROOT/scripts/ops_lib.sh" | shasum | cut -d' ' -f1; }   # libraries included: a sourced file is read once at start
SELF_SUM="$(code_sum)"

main() {
  [ -f "$PROMPT_FILE" ] || { log "프롬프트 파일 없음: $PROMPT_FILE"; exit 1; }
  [ -f "$PROMPT_FILE_SCOPE" ] || { log "프롬프트 파일 없음: $PROMPT_FILE_SCOPE"; exit 1; }
  "${VQ[@]}" whoami | grep -q '"role": "verify"' || {
    log "이 워크트리의 DB 역할이 verify 가 아니다 - .env 의 DATABASE_URL 확인"; exit 1; }

  mkdir -p "$LOG_ROOT"
  ops_runner_begin verify
  trap 'exit 130' INT
  trap 'ops_runner_exit verify $?' EXIT
  log "verify 러너 시작 (model=$MODEL: 발견확인 ${FINDING_MODEL:-설정파일} / 전체대조·재확인 ${FULL_MODEL:-설정파일}, timeout=${RUN_TIMEOUT}s, max-turns=$MAX_TURNS)"

  # Full-model slots claimed outside kv runner.full_model_hours are handed back and skipped
  # until the window opens (Pro plan, docs/plans/pro_plan_budget_policy_2026-11-17.md).
  # Entries are "<scope>/<slot>" (a report slot and a note slot of the same company share a key).
  DEFERRED=()
  # Slots that ended without a conclusion twice on the same evidence: not claimed again by this process
  # (the record file keeps the count, so a restart holds them again after one claim).
  HELD=()

  while :; do
    if [ -e "$STOP_FILE" ]; then
      log "STOP 파일 발견 - 정지 (재개하려면 파일 삭제 후 다시 실행)"
      exit 0
    fi

    free=$(free_gb)
    if [ -n "$free" ] && [ "$free" -lt "$MIN_FREE_GB" ]; then
      log "디스크 여유 ${free}GB < ${MIN_FREE_GB}GB - 정지"
      notify "[verify 러너 정지] 디스크 여유 ${free}GB (<${MIN_FREE_GB}GB)"
      exit 4
    fi

    budget=$("${VQ[@]}" runner budget)
    if [ "$(printf '%s' "$budget" | jq -r '.stop')" = "true" ]; then
      n=$(printf '%s' "$budget" | jq -r '.measured_runs')
      log "파일럿 목표 ${n}회 완료 - 러너 정지"
      notify "[verify 러너] 파일럿 측정 ${n}회 완료 - 정지. 튜닝 분석 대기"
      exit 0
    fi
    wait_s=$(printf '%s' "$budget" | jq -r '.wait_seconds')
    if [ "${wait_s:-0}" -gt 0 ]; then
      log "사용량 예산 대기 ${wait_s}s"
      sleep "$(( wait_s < 1800 ? wait_s : 1800 ))"
      continue
    fi

    sync_code
    # main() is parsed once at start, so a pulled change to THIS script would otherwise only
    # take effect after a manual restart (it did: the tab cleanup and max-turns 120 stayed
    # inactive for hours). Re-exec between runs when the file changed.
    if [ "$(code_sum)" != "$SELF_SUM" ]; then
      log "러너 스크립트가 갱신됨 - 새 버전으로 재시작"
      exec "$SELF" "$@"
    fi
    prune_logs

    # fix-side "no code fix needed" releases (batch mark-fixed --verdict no_fix): withdraw them
    # here, without a model run, so neither side re-investigates them (2026-10-03).
    wr=$("${VQ[@]}" withdraw-released --json 2>&1) || log "withdraw-released 실패: $wr"
    nw=$(printf '%s' "$wr" | jq -r '.withdrawn | length' 2>/dev/null)
    [ -n "$nw" ] && [ "$nw" != "0" ] && log "no_fix 반려 withdraw: $wr"

    full_wait=$("${VQ[@]}" runner full-gate | jq -r '.wait_seconds // 0')
    if [ "${full_wait:-0}" -eq 0 ] && [ "${#DEFERRED[@]}" -gt 0 ]; then
      log "full-model 시간대 진입 - 미뤄둔 슬롯 ${#DEFERRED[@]}개 다시 대상"
      DEFERRED=()
    fi

    SCOPE=report
    ex=(); for d in ${DEFERRED[@]+"${DEFERRED[@]}"} ${HELD[@]+"${HELD[@]}"}; do [ "${d%%/*}" = report ] && ex+=("${d#*/}"); done
    slot=$("${VQ[@]}" claim --json ${ex[@]+--exclude "${ex[@]}"} | jq -r '.slot // empty')
    if [ -z "$slot" ]; then
      for sc in "${SCOPES[@]}"; do
        ex=(); for d in ${DEFERRED[@]+"${DEFERRED[@]}"} ${HELD[@]+"${HELD[@]}"}; do [ "${d%%/*}" = "$sc" ] && ex+=("${d#*/}"); done
        slot=$("${VQ[@]}" claim --scope "$sc" --json ${ex[@]+--exclude "${ex[@]}"} | jq -r '.slot // empty')
        if [ -n "$slot" ]; then SCOPE=$sc; break; fi
      done
    fi
    if [ -z "$slot" ] && [ "${#DEFERRED[@]}" -gt 0 ] && [ "${full_wait:-0}" -gt 0 ]; then
      log "발견확인 슬롯 없음 - full-model 슬롯 ${#DEFERRED[@]}개는 시간대까지 대기 ${full_wait}s"
      sleep "$(( full_wait < 1800 ? full_wait : 1800 ))"
      continue
    fi
    if [ -z "$slot" ]; then
      # With the machine gate on, model work appears as the machine pass progresses.
      unchecked=$("${VQ[@]}" status --json | jq -r '(.machine.unchecked_pending_filings // 0) + (.machine.scope_unchecked_pending_filings // {} | add // 0)')
      if [ "${unchecked:-0}" -gt 0 ]; then
        log "모델 대상 슬롯 없음 - 기계 대조 진행 대기(미대조 필링 ${unchecked}) 10분"
        sleep 600
        continue
      fi
      log "대기 슬롯 없음 - 종료"
      exit 0
    fi

    day_dir="$LOG_ROOT/$(date '+%Y-%m-%d')"
    mkdir -p "$day_dir"
    logf="$day_dir/${SCOPE}_${slot//:/_}_$(date '+%H%M%S').json"
    EFFORT=""; SLOT_TIMEOUT=""; record=(); group=1; evidence=""
    if [ -n "$FORCE_MODEL" ]; then
      MODEL="$FORCE_MODEL"; why="forced"
    else
      pick=$("${VQ[@]}" runner model --scope "$SCOPE" --slot "$slot" \
             ${FINDING_MODEL:+--finding-model "$FINDING_MODEL"} ${FULL_MODEL:+--full-model "$FULL_MODEL"})
      MODEL=$(printf '%s' "$pick" | jq -r '.model // empty'); why=$(printf '%s' "$pick" | jq -r '.reason // empty')
      if [ -n "$MODEL" ]; then
        EFFORT=$(printf '%s' "$pick" | jq -r '.effort // empty')
        SLOT_TIMEOUT=$(printf '%s' "$pick" | jq -r '.timeout_s // empty')
        evidence=$(printf '%s' "$pick" | jq -r '.evidence'); group=$(printf '%s' "$pick" | jq -r '.group // 1')
        record=(--task "$(printf '%s' "$pick" | jq -r '.task')" --evidence "$evidence")
        [ "$(printf '%s' "$pick" | jq -r '.escalated')" = true ] && record+=(--escalated)
      else
        MODEL="${FULL_MODEL:-sonnet}"; why="fallback"
      fi
      if [ "$(printf '%s' "$pick" | jq -r '.hold // false')" = true ]; then
        "${VQ[@]}" runner defer --scope "$SCOPE" --slot "$slot" >/dev/null \
          || log "슬롯 반납 실패: $slot (리스 만료로 풀림)"
        HELD+=("$SCOPE/$slot")
        log "새 근거 없음 - 보류함: $SCOPE $slot ($why, 결론 없는 회차 반복)"
        continue
      fi
      if [ "$why" != "findings" ] && [ "${full_wait:-0}" -gt 0 ]; then
        "${VQ[@]}" runner defer --scope "$SCOPE" --slot "$slot" >/dev/null \
          || log "슬롯 반납 실패: $slot (리스 만료로 풀림)"
        DEFERRED+=("$SCOPE/$slot")
        log "full-model 슬롯 미룸: $SCOPE $slot ($why) - 시간대 밖"
        continue
      fi
    fi
    # Finding slots of one company in one session (runner_models.json "group", only on an active candidate).
    slots=("$slot"); evs=("$evidence")
    if [ "$SCOPE" = report ] && [ "$group" -gt 1 ] && [ -f "$PROMPT_FILE_GROUP" ]; then
      more=$("${VQ[@]}" runner group --slot "$slot" --size "$group") || { log "묶음 점유 실패 - $slot 하나만 진행"; more="[]"; }
      while read -r s e; do [ -n "$s" ] && { slots+=("$s"); evs+=("$e"); }; done \
        < <(printf '%s' "$more" | jq -r '.[] | "\(.slot) \(.evidence)"')
    fi
    run_id=$("${VQ[@]}" runner start --scope "$SCOPE" --slot "$slot" --model "$MODEL")
    members=(--member "$run_id=$slot=$evidence")
    kept=("$slot")
    for ((k = 1; k < ${#slots[@]}; k++)); do
      rid=$("${VQ[@]}" runner start --slot "${slots[k]}" --model "$MODEL")
      if [ -z "$rid" ]; then      # no run record: hand the slot back instead of running it unrecorded
        "${VQ[@]}" runner defer --slot "${slots[k]}" >/dev/null || log "슬롯 반납 실패: ${slots[k]} (리스 만료로 풀림)"
        continue
      fi
      members+=(--member "$rid=${slots[k]}=${evs[k]}"); kept+=("${slots[k]}")
    done
    slots=("${kept[@]}")
    if [ "$SCOPE" = report ]; then pf="$PROMPT_FILE"; else pf="$PROMPT_FILE_SCOPE"; fi
    prompt="$(cat "$pf")

  ---
  이번 실행의 scope: $SCOPE
  이번 실행의 슬롯: $slot   (run_id=$run_id)
  임시 파일(이슈 JSON 등)은 $day_dir 아래에만 쓴다."
    if [ "${#slots[@]}" -gt 1 ]; then
      list=$(printf ', %s' "${slots[@]}")
      prompt="$(cat "$pf")

$(cat "$PROMPT_FILE_GROUP")

  ---
  이번 실행의 슬롯 묶음(이 순서대로): ${list:2}   (run_id=$run_id)
  임시 파일(이슈 JSON 등)은 $day_dir 아래에만 쓴다."
    fi

    log "run $run_id 시작: $SCOPE ${slots[*]} (model=$MODEL, $why)"
    snap=$(snapshot_tabs)
    run_claude "$prompt" "$logf"
    rc=$?
    if [ "${#slots[@]}" -gt 1 ]; then
      res=$("${VQ[@]}" runner finish-group --log "$logf" --exit-code "$rc" --task finding --model "$MODEL" \
            ${EFFORT:+--effort "$EFFORT"} "${members[@]}")
    else
    res=$("${VQ[@]}" runner finish --scope "$SCOPE" --run-id "$run_id" --log "$logf" --exit-code "$rc" \
          --slot "$slot" --model "$MODEL" ${EFFORT:+--effort "$EFFORT"} ${record[@]+"${record[@]}"})
    fi
    log "run $run_id 종료(rc=$rc): $res"
    fresh=$(close_new_tabs "$snap")
    [ -n "$fresh" ] && [ "$fresh" != "0" ] && log "회차 새 탭 ${fresh}개 닫음"
    closed=$(close_slot_tabs "$slot")
    [ -n "$closed" ] && [ "$closed" != "0" ] && log "탭 ${closed}개 닫음"
    blank=$(close_blank_tabs)
    [ -n "$blank" ] && [ "$blank" != "0" ] && log "빈 새 탭 ${blank}개 닫음"

    # A deferred slot waits for a fresh machine comparison; run it now instead of up to POLL_S later.
    if printf '%s' "$res" | grep -q '"outcome": "deferred"'; then
      VQ_ACTOR=camp_run:machine "${VQ[@]}" machine run --limit 1 >/dev/null 2>&1 \
        || log "deferred 슬롯 즉시 기계 대조 실패 - 데몬이 처리"
    fi

    if printf '%s' "$res" | grep -q '"outcome": "chrome_down"'; then
      if printf '%s' "$res" | grep -q '"stop": true'; then
        log "Chrome 확장 연결 안 됨 - 자동 실행 반복 실패, 러너 정지 (STOP_VERIFY 작성, 알림 발송됨). 연결 복구 후 STOP_VERIFY 삭제하고 재시작"
        exit 6
      fi
      log "Chrome 확장 연결 안 됨 - Chrome 자동 실행 후 재시도"
    fi
    if printf '%s' "$res" | grep -q '"stop": true'; then
      log "연속 실패 - 러너 정지 (알림 발송됨)"
      exit 5
    fi
    sleep "$PAUSE"
  done
}

main "$@"
exit $?
