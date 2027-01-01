#!/bin/bash
# Fix runner: one fresh `claude -p` per job (a work order, an answered batch, a finished reload, a new batch), until stopped.
#
# Same idea as verify_runner.sh: a long interactive session accumulates context, gets autocompacted and loses the rules.
# Here every run starts empty and all state is in the DB (verification schema) and the work-order files.
#
# Run it in the fix worktree (camp_err_review), inside tmux window `fixit`:
#   cd /Users/taejin/Project/tj_finance/.claude/worktrees/camp_err_review && caffeinate -i scripts/fix_runner.sh
# Stop it gracefully (the current job finishes first):
#   touch ~/.claude/notify/STOP_FIX
#
# See what it would take next, without a model and without touching anything but the checkout (ff-only):
#   scripts/fix_runner.sh --dry-run
#
# Design: docs/plans/verification_workflow_orchestration_2026-12-20.md section 3-1. Prompt: docs/verification/fix_prompt.md
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
PY="${VQ_PYTHON:-/Users/taejin/Project/tj_finance/.venv/bin/python}"
VQ=("$PY" scripts/vq.py)
STOP_FILE="${STOP_FIX_FILE:-$HOME/.claude/notify/STOP_FIX}"
NOTIFY="${NOTIFY:-$HOME/.claude/notify/telegram.sh}"
PROMPT_FILE="$ROOT/docs/verification/fix_prompt.md"
LOG_ROOT="$ROOT/logs/fix_runner"
RUNS_TSV="$LOG_ROOT/runs.tsv"
STATE_DIR="$LOG_ROOT/state"
RUN_TIMEOUT="${VQ_FIX_TIMEOUT:-7200}"          # 2 hours per job
MAX_TURNS="${VQ_FIX_MAX_TURNS:-150}"
MODEL_DEFAULT="${VQ_FIX_MODEL:-sonnet}"        # CLAUDE.md model policy: Sonnet, Opus only for rule design / hard root causes
MODEL_HARD="${VQ_FIX_MODEL_HARD:-opus}"
PAUSE="${VQ_FIX_PAUSE:-30}"
IDLE_WAIT="${VQ_FIX_IDLE_WAIT:-1800}"
MIN_FREE_GB="${VQ_MIN_FREE_GB:-50}"
MAX_FAILS="${VQ_FIX_MAX_FAILS:-3}"
MAX_BLOCKED="${VQ_FIX_MAX_BLOCKED:-4}"
MAX_TEST_FAILS="${VQ_FIX_MAX_TEST_FAILS:-2}"
SCRATCH="${VQ_FIX_SCRATCH:-/private/tmp/claude-501/s/fix_runner}"   # a folder of its own: other sessions keep files next to it

FOLLOWUP_FILE="$SCRATCH/followup.md"           # the draft a session leaves (fix_prompt.md section 8)

# shellcheck source=scripts/fix_lib.sh
. "$ROOT/scripts/fix_lib.sh"
# shellcheck source=scripts/git_lock_lib.sh
. "$ROOT/scripts/git_lock_lib.sh"
# shellcheck source=scripts/ops_lib.sh
. "$ROOT/scripts/ops_lib.sh"

# Enforced with --permission-mode dontAsk: anything not listed is denied outright (absolute paths need a leading "//").
# A "*" in the middle of a Bash rule is not a wildcard in claude 2.1.353: "Bash($PY scripts/*:*)" denied every vq.py call
# (probe 2026-12-23: "scripts/vq.py:*" passes, the mid-string star form denies). So each script the prompt runs is named exactly.
# A Write rule alone does not open a folder outside the worktree: every write to SCRATCH was denied until --add-dir named it and an
# Edit rule covered it (file writes are matched by Edit rules; probe 2026-12-26), so no session could build an on/off comparison. Its scripts run as `$PY -I <file>`.
ALLOWED_TOOLS=(
  "Read" "Grep" "Glob"
  "Edit(/$ROOT/**)" "Write(/$ROOT/**)" "Edit(/$SCRATCH/**)" "Write(/$SCRATCH/**)"
  "Bash($PY scripts/vq.py:*)" "Bash($PY scripts/recheck_note_issues_2026-12-18.py:*)"
  "Bash($PY scripts/show_note_source.py:*)" "Bash($PY scripts/machine_note_one_filing_2026-12-18.py:*)"
  "Bash(node /Users/taejin/.claude/plugins/cache/claude-dashboard/claude-dashboard/1.27.0/dist/check-usage.js:*)"
  "Bash($PY -m pytest:*)" "Bash($PY -I:*)"
  "Bash(git status:*)" "Bash(git diff:*)" "Bash(git log:*)" "Bash(git show:*)" "Bash(git add:*)" "Bash(git commit:*)"
  "Bash(git fetch:*)" "Bash(git merge --ff-only:*)" "Bash(git rev-parse:*)" "Bash(git push origin HEAD:main)"
  "Bash(command grep:*)" "Bash(ls:*)" "Bash(wc:*)" "Bash(sort:*)" "Bash(head:*)" "Bash(tail:*)" "Bash(cat:*)" "Bash(awk:*)" "Bash(cut:*)" "Bash(date:*)"
)
DISALLOWED_TOOLS=(
  "NotebookEdit"
  "Bash(git push --force:*)" "Bash(git push -f:*)" "Bash(git push --force-with-lease:*)" "Bash(git stash:*)" "Bash(git reset --hard:*)"
  "Bash(psql:*)" "Bash(dropdb:*)" "Bash(rm -rf:*)" "Bash(rm -r:*)"
  "Bash($PY scripts/vq.py batch reload:*)"   # user decision 2026-12-27: reload_worker.sh runs every reload, any size
  "Bash(*telegram.sh*)" "Write(/$ROOT/raw_report/**)" "Edit(/$ROOT/raw_report/**)"
)

notify() {
  [ -x "$NOTIFY" ] || return 0
  local st=queued
  "$NOTIFY" "$1" >/dev/null 2>&1 && st=sent
  printf '%s  fix_runner %s %s\n' "$(date '+%m-%d %H:%M:%S')" "$st" "$1" >> "$HOME/.claude/notify/sent.log"
}

free_gb() { df -g /opt/homebrew/var 2>/dev/null | awk 'NR==2 {print $4}'; }
prune_logs() { find "$LOG_ROOT" -type f -mtime +30 -not -name runs.tsv -delete 2>/dev/null; }

merge_tests() {
  mkdir -p "$LOG_ROOT"
  "$PY" -m pytest tests/ fin2/tests/ -q -p no:cacheprovider > "$LOG_ROOT/merge_tests.log" 2>&1
}

# Fast-forward to origin/main. Unpushed commits on a moved main are merged, tested and pushed (publish_diverged); anything
# else that fails (local changes, git lock, conflict, failing test) stops the runner instead of running old code.
sync_code() {  # $1 = --dry-run: never merge or push
  git fetch -q origin main || { fix_log "git fetch 실패 - 이번 회차는 현재 코드로 진행"; return 0; }
  if ! git merge --ff-only -q origin/main; then
    clear_dead_lock      # a dead or briefly held index.lock is not "local changes" (scripts/git_lock_lib.sh)
    if ! git merge --ff-only -q origin/main; then
      if [ "${1:-}" != "--dry-run" ] && publish_diverged merge_tests; then
        fix_log "로컬 커밋과 origin/main 병합 - 테스트 통과, push 완료"
        return 0
      fi
      fix_log "코드 동기화 실패(변경·락·충돌·테스트·push) - 러너 정지 (테스트 로그: $LOG_ROOT/merge_tests.log)"
      notify "[fix 러너 정지] camp_err_review 코드 동기화 실패 - 로컬 변경, git 락, 병합 충돌 또는 테스트 확인 필요"
      exit 3
    fi
  fi
}

# macOS has no coreutils `timeout`; perl's alarm survives exec so claude itself gets SIGALRM.
run_claude() {  # $1 = prompt, $2 = model, $3 = log file, $4 = effort, $5 = timeout; returns claude's exit code (124 on timeout)
  perl -e 'alarm shift; exec @ARGV' "${5:-$RUN_TIMEOUT}" \
    claude -p "$1" --output-format json --max-turns "$MAX_TURNS" --model "$2" ${4:+--effort "$4"} \
    --permission-mode dontAsk --add-dir "$SCRATCH" \
    --allowedTools "${ALLOWED_TOOLS[@]}" --disallowedTools "${DISALLOWED_TOOLS[@]}" \
    > "$3" 2>"$3.err"
  local rc=$?
  [ "$rc" -eq 142 ] && rc=124
  return "$rc"
}

# result_line LOGFILE -> the `FIX_RESULT:` line the session ended with ("" when none)
result_line() { jq -r '.result // empty' "$1" 2>/dev/null | command grep -a '^FIX_RESULT:' | tail -1; }

SELF="$ROOT/scripts/fix_runner.sh"
code_sum() { cat "$SELF" "$ROOT/scripts/git_lock_lib.sh" "$ROOT/scripts/fix_lib.sh" "$ROOT/scripts/ops_lib.sh" | shasum | cut -d' ' -f1; }   # libraries included: a sourced file is read once at start
SELF_SUM="$(code_sum)"

# One job per loop. Sets JOB_KIND (order|answered|resume|close|finish|new), JOB_ARG, JOB_NOTE and JOB_KEY (what a blocked job is
# remembered by); returns 1 when there is nothing to do, 2 when the queue could not be read.
pick_job() {
  local q f id grp sc et n
  JOB_KIND=""; JOB_ARG=""; JOB_NOTE=""; JOB_KEY=""
  # Work already started is ended before new work: behind the orders, finished reloads waited for hours (up to 5 orders a
  # day of up to 2 h each; batches 549/550/553, 2026-12-31). Only a daily-pipeline recovery order goes first.
  if f="$(pick_order urgent)" && [ -n "$f" ]; then JOB_KIND=order; JOB_ARG="$f"; JOB_NOTE="$(basename "$f" .md)"; return 0; fi
  if q="$(queue_json)"; then
    if id="$(orphan_batch_id "$STATE_DIR" "$q")"; then
      JOB_KIND=resume; JOB_ARG="$id"; JOB_NOTE="batch $id (끊긴 작업 이어받기)"; return 0; fi
    # a finished batch is closed while OTHER batches reload; only the batch being reloaded right now waits
    # a reload that ended with nothing to mark: close it without a model
    id="$(finish_done_only_ids "$q" | without_reloading | head -1)"
    if [ -n "$id" ]; then JOB_KIND=close; JOB_ARG="$id"; JOB_NOTE="batch $id (재적재 끝, 이슈 없음)"; return 0; fi
    if id="$(finish_with_fixing_ids "$q" | without_reloading | first_free "$STATE_DIR" finish)"; then
      JOB_KIND=finish; JOB_ARG="$id"; JOB_KEY="finish:$id"; JOB_NOTE="batch $id (재적재 끝, 마무리)"; return 0; fi
  else
    q=""
  fi
  if f="$(pick_order)" && [ -n "$f" ]; then JOB_KIND=order; JOB_ARG="$f"; JOB_NOTE="$(basename "$f" .md)"; return 0; fi
  [ -n "$q" ] || return 2
  if id="$(answered_batch_ids "$q" | first_free "$STATE_DIR" answered)"; then
    JOB_KIND=answered; JOB_ARG="$id"; JOB_KEY="answered:$id"; JOB_NOTE="batch $id (답이 온 판단)"; return 0; fi
  # unassigned issues of all three scopes; the runner picks the group so that it can remember a blocked one
  if grp="$(new_groups "$q" | while read -r sc et n; do
              job_blocked "$STATE_DIR" "new:$sc:$et" || { printf '%s %s %s' "$sc" "$et" "$n"; break; }; done)" && [ -n "$grp" ]; then
    read -r sc et n <<<"$grp"
    JOB_KIND=new; JOB_ARG="$sc $et"; JOB_KEY="new:$sc:$et"; JOB_NOTE="새 배치($sc $et, 이슈 ${n}건)"; return 0
  fi
  return 1
}

job_prompt() {
  local body
  case "$JOB_KIND" in
    order)    body="작업 지시서: $JOB_ARG"$'\n'"---"$'\n'"$(cat "$JOB_ARG")" ;;
    answered) body="답이 온 판단이 걸린 배치 $JOB_ARG 를 처리한다: \`vq.py fix-queue\` 와 \`vq.py decision list\` 로 답을 읽고 그 답대로 진행한다." ;;
    resume)   body="배치 $JOB_ARG 는 앞 회차가 시간 제한 등으로 끊겨 \`open\` 으로 남았다. 앞 회차 로그: $(orphan_log "$STATE_DIR" "$JOB_ARG"). 먼저 \`vq.py batch status $JOB_ARG\`, \`git log\`, $SCRATCH 의 중간 결과를 보고 끝난 일은 다시 하지 않는다. 남은 일(검증, 대상 추가, 재적재 요청 또는 \`mark-fixed\`)을 끝낸다. 이번에도 시간 제한이 있다: 오래 걸리는 전수 스캔을 끝까지 기다리지 말고, 확인된 대상으로 재적재를 먼저 요청한 뒤 남은 스캔은 후속 지시서 초안(followup)으로 남긴다. 이어받기는 한 번뿐이다." ;;
    finish)   body="배치 $JOB_ARG 의 재적재가 끝났다. 실패한 필링이 있으면(\`vq.py batch status $JOB_ARG\` 의 failed) 사유를 먼저 보고 배치 노트에 남긴다. 대상 필링을 검증하고(무작위 재추출 대조, 남은 증상, 이슈 필링을 기계로 다시 대조) \`mark-fixed\`(판정표대로 --exclude/--verdict)·\`batch set $JOB_ARG --status done --note ...\` 로 마무리한다." ;;
    new)      body="새 배치: scope \`${JOB_ARG% *}\` 의 error_type \`${JOB_ARG#* }\` 묶음(\`vq.py issues --type ${JOB_ARG#* } --scope ${JOB_ARG% *}\`)에서 원인이 같은 한 덩어리를 골라 처리한다(시총 상위·DQ3 먼저). \`batch new\` 에는 \`--scope ${JOB_ARG% *} --issues\` 를 쓴다. 다른 묶음은 이번 회차에 손대지 않는다." ;;
  esac
  printf '%s\n\n---\n이번 회차의 일: %s\n%s\n임시 파일은 %s 아래에만 쓴다.\n' "$(cat "$PROMPT_FILE")" "$JOB_NOTE" "$body" "$SCRATCH"
}

main() {
  [ -f "$PROMPT_FILE" ] || { fix_log "프롬프트 파일 없음: $PROMPT_FILE"; exit 1; }
  "${VQ[@]}" whoami | command grep -q '"role": "fix"' || { fix_log "이 워크트리의 DB 역할이 fix 가 아니다 - .env 의 DATABASE_URL 확인"; exit 1; }
  mkdir -p "$LOG_ROOT" "$STATE_DIR" "$FIX_ORDERS_DIR"/{pending,running,done,blocked} "$SCRATCH"  # the job's allowed mkdir is not in the allowlist, so the scratch dir is made here
  # a restart is a person saying "try again": old counters made the first failure after it stop the runner (4 in a row, 12-23)
  [ "${1:-}" = "--dry-run" ] || rm -f "$STATE_DIR"/consecutive_*
  fix_log "fix 러너 시작 (model=$MODEL_DEFAULT, timeout=${RUN_TIMEOUT}s, max-turns=$MAX_TURNS)"
  if [ "${1:-}" != "--dry-run" ]; then
    ops_runner_begin fix
    trap 'exit 130' INT
    trap 'ops_runner_exit fix $?' EXIT
  fi

  while :; do
    if [ -e "$STOP_FILE" ] && [ "${1:-}" != "--dry-run" ]; then fix_log "STOP 파일 발견 - 정지 (재개하려면 파일 삭제 후 다시 실행)"; exit 0; fi

    free=$(free_gb)
    if [ -n "$free" ] && [ "$free" -lt "$MIN_FREE_GB" ]; then
      fix_log "디스크 여유 ${free}GB < ${MIN_FREE_GB}GB - 정지"
      notify "[fix 러너 정지] 디스크 여유 ${free}GB (<${MIN_FREE_GB}GB)"
      exit 4
    fi

    budget=$("${VQ[@]}" runner budget 2>/dev/null)
    wait_s=$(printf '%s' "$budget" | jq -r '.wait_seconds // 0' 2>/dev/null)
    if [ "${wait_s:-0}" -gt 0 ] && [ "${1:-}" != "--dry-run" ]; then
      fix_log "사용량 예산 대기 ${wait_s}s"
      sleep "$(( wait_s < 1800 ? wait_s : 1800 ))"
      continue
    fi

    sync_code "${1:-}"
    if [ "$(code_sum)" != "$SELF_SUM" ]; then
      fix_log "러너 스크립트가 갱신됨 - 새 버전으로 재시작"
      exec "$SELF" "$@"
    fi
    prune_logs
    [ "${1:-}" = "--dry-run" ] || ops_supervise

    pick_job; picked=$?
    if [ "$picked" -eq 2 ]; then
      fix_log "큐 조회 실패(DB 확인) - 300s 뒤 재시도"
      sleep 300
      continue
    elif [ "$picked" -ne 0 ]; then
      fix_log "할 일 없음 - ${IDLE_WAIT}s 대기 (막힌 일: $STATE_DIR/blocked_jobs.tsv)"
      sleep "$IDLE_WAIT"
      continue
    fi
    if [ "${1:-}" = "--dry-run" ]; then
      printf 'dry-run: %s | %s | key=%s\n' "$JOB_KIND" "$JOB_NOTE" "${JOB_KEY:--}"; exit 0
    fi

    # model-free job: a finished reload without issues just closes
    if [ "$JOB_KIND" = close ]; then
      res="$("${VQ[@]}" batch set "$JOB_ARG" --status done --note "재적재 완료, 마무리할 이슈 없음(fix_runner 자동 마무리 $(date '+%Y-%m-%d %H:%M'))" 2>&1 | tail -1)"
      fix_log "배치 $JOB_ARG 자동 done: $res"
      printf '%s\t%s\t%s\t%s\n' "$(date '+%F %T')" close "$JOB_NOTE" "$res" >> "$RUNS_TSV"
      continue
    fi

    # model/effort from scripts/runner_models.json; the order's own `model:` (or VQ_FIX_MODEL) wins over the file
    m="${VQ_FIX_MODEL:-}"; origin=""
    if [ "$JOB_KIND" = order ]; then
      om="$(order_field "$JOB_ARG" model)"; [ -n "$om" ] && m="$om"
      origin="$(order_field "$JOB_ARG" origin)"
    fi
    cost_key="${JOB_KEY:-fix:$JOB_NOTE}"
    pick="$("${VQ[@]}" runner fix-model --kind "$JOB_KIND" ${m:+--model "$m"} --origin "$origin" --key "$cost_key" 2>/dev/null)"
    MODEL="$(jq -r '.model // empty' <<<"$pick" 2>/dev/null)"
    EFFORT="$(jq -r '.effort // empty' <<<"$pick" 2>/dev/null)"
    job_timeout="$(jq -r '.timeout_s // empty' <<<"$pick" 2>/dev/null)"
    task="$(jq -r '.task // empty' <<<"$pick" 2>/dev/null)"
    escalated=""; [ "$(jq -r '.escalated // false' <<<"$pick" 2>/dev/null)" = true ] && escalated=1
    [ -n "$MODEL" ] || MODEL="${m:-$MODEL_DEFAULT}"    # a broken config must not stop the fix work
    if [ "$(jq -r '.hold // false' <<<"$pick" 2>/dev/null)" = true ] && [ -n "$JOB_KEY" ]; then
      fix_log "상향까지 실패한 일 - 보류함: $JOB_NOTE"
      block_job "$STATE_DIR" "$JOB_KEY" "상향 조합까지 결론 없음"
      continue
    fi
    day_dir="$LOG_ROOT/$(date '+%Y-%m-%d')"; mkdir -p "$day_dir"
    logf="$day_dir/${JOB_KIND}_$(date '+%H%M%S').json"
    order_file=""
    if [ "$JOB_KIND" = order ]; then order_file="$(move_order "$JOB_ARG" running)"; JOB_ARG="$order_file"; fi

    auto=""; auto_src=""
    if [ -n "$order_file" ] && [ "$(order_field "$order_file" origin)" = auto ]; then
      auto=1; auto_src="$(order_field "$order_file" source)"; auto_order_mark "$STATE_DIR" "$JOB_NOTE"
    fi
    was_dirty=""; tree_dirty && was_dirty=1       # edits that were here before the job (a returned order, a person) are left alone
    untracked_files > "$STATE_DIR/untracked_before"
    rm -f "$FOLLOWUP_FILE"                       # a draft of an earlier job must not be filed for this one

    # one retry only: the entry goes away when the retry starts, and a cut-off retry is not recorded again
    [ "$JOB_KIND" = resume ] && resume_log="$(orphan_log "$STATE_DIR" "$JOB_ARG")"
    job_text="$(job_prompt)"
    [ "$JOB_KIND" = resume ] && drop_orphan "$STATE_DIR" "$JOB_ARG"
    job_start="$(date '+%F %T')"

    fix_log "job 시작: $JOB_KIND $JOB_NOTE (model=$MODEL, effort=${EFFORT:-default})"
    run_claude "$job_text" "$MODEL" "$logf" "$EFFORT" "$job_timeout"
    rc=$?
    line="$(result_line "$logf")"
    outcome="$(job_outcome "$line" "$logf")"
    fix_log "job 종료(rc=$rc): ${line:-FIX_RESULT 없음}"
    printf '%s\t%s\t%s\t%s\t%s\n' "$(date '+%F %T')" "$JOB_KIND" "$JOB_NOTE" "$rc" "${line:-none}" >> "$RUNS_TSV"

    # a first timeout of an order is not a failed order: it goes back to pending once and goes on with its own batch
    resume_order=""; can_resume_order "$order_file" "$rc" "$outcome" && resume_order=1
    kept_patch=""

    # a batch left open is taken over by the next job; a returned order goes on with its own batch instead
    if { [ -z "$line" ] && [ "$JOB_KIND" != resume ] && [ "$outcome" != usage_limit ] && [ -z "$resume_order" ]; } ||
       { [ "$outcome" = usage_limit ] && [ -z "$order_file" ]; }; then
      if q_now="$(queue_json)"; then
        for id in $(record_orphans "$STATE_DIR" "$job_start" "$JOB_ARG" "$q_now" "$logf"); do
          fix_log "배치 $id 이 open 으로 남음 - 다음 회차에 이어받는다"
        done
      else
        fix_log "큐 조회 실패 - open 으로 남은 배치를 기록하지 못함(로그: $logf)"
      fi
    fi

    [ -n "$task" ] && "${VQ[@]}" runner record --task "$task" --key "$cost_key" --outcome "$outcome" --model "$MODEL" \
      ${EFFORT:+--effort "$EFFORT"} ${escalated:+--escalated} --log "$logf" >/dev/null 2>&1
    # An order that goes back to pending resumes with its edits; in every other case the tree is cleaned for the next job.
    if [ -z "$was_dirty" ] && ! { [ "$outcome" = test_fail ] && [ -n "$order_file" ] && [ -z "$auto" ]; }; then
      if patch="$(set_aside_edits "$LOG_ROOT/unfinished" "$STATE_DIR/untracked_before")"; then
        fix_log "커밋 안 된 수정을 따로 보관하고 작업 폴더를 되돌림: $patch"
        kept_patch="$patch"
        line="${line:-FIX_RESULT 없음} · 커밋 안 된 수정: $patch"
      fi
    fi
    if [ -n "$order_file" ]; then
      case "$outcome" in
        ok)        move_order "$order_file" done "${line#FIX_RESULT: }" >/dev/null ;;
        usage_limit) move_order "$order_file" pending "사용량 때문에 중단, 다시 대기. 앞 회차가 남긴 커밋·open 배치가 있는지 먼저 확인하고 이어서 한다: ${line#FIX_RESULT: }" >/dev/null ;;
        test_fail) if [ -n "$auto" ]; then move_order "$order_file" blocked "${line#FIX_RESULT: }" >/dev/null   # one try only
                   else move_order "$order_file" pending "테스트 실패로 되돌림: ${line#FIX_RESULT: }" >/dev/null; fi ;;
        *)         if [ -n "$resume_order" ]; then
                     requeue_order "$order_file" "$kept_patch" "$SCRATCH"; fix_log "시간 초과: $JOB_NOTE 를 pending 으로 되돌림(한 번 이어받는다)"
                   else move_order "$order_file" blocked "${line:-FIX_RESULT 없음(rc=$rc)}" >/dev/null; fi ;;
      esac
    fi

    if [ "$JOB_KIND" = resume ] && [ "$outcome" != ok ] && [ "$outcome" != usage_limit ]; then
      notify "[fix 러너] 배치 $JOB_ARG 이어받기도 끝내지 못함 - open 상태 확인 필요 (앞 로그: ${resume_log##*/})"
    fi

    # Finish jobs come before the orders, so one that leaves its batch as it was would be taken again and hold them all up.
    if [ "$JOB_KIND" = finish ] && [ "$outcome" = ok ] && q_now="$(queue_json)" &&
       finish_with_fixing_ids "$q_now" | command grep -qx "$JOB_ARG"; then
      block_job "$STATE_DIR" "$JOB_KEY" "마무리 작업이 끝났는데 배치가 reloading 그대로"
      fix_log "배치 $JOB_ARG 이 마무리되지 않고 남음 - 한동안 다시 잡지 않는다"
      notify "[fix 러너] 배치 $JOB_ARG 마무리 작업 뒤에도 reloading - 확인 필요"
    fi

    # A blocked job is a finished answer ("I cannot decide this"), not a crash: remember it and take the next one.
    if [ "$outcome" = blocked ] && [ -n "$JOB_KEY" ]; then block_job "$STATE_DIR" "$JOB_KEY" "$line"; fi

    # Follow-up orders (fix_lib.sh). An automatic order is not escalated again: the user is told instead.
    job_id="${JOB_KEY:-order:$JOB_NOTE}"; new_order=""
    if [ "$outcome" = usage_limit ]; then        # the job comes back by itself; only a defect it wrote down is filed
      new_order="$(file_followup defect "$job_id" "$FOLLOWUP_FILE" "$MODEL_HARD" "$line" "$logf")" || new_order=""
    elif [ -n "$resume_order" ]; then :          # back in pending: nothing for the user to do yet
    elif [ -n "$auto" ] && [ "$outcome" != ok ]; then
      if ! waits_for_user "$line"; then notify "$(order_message "$MODEL" "$JOB_NOTE" "$outcome" "$rc" "$line" "${job_timeout:-$RUN_TIMEOUT}")"; fi
    elif [ -n "$order_file" ] && [ "$outcome" = fail ]; then      # a hand-written order: it went to blocked/ without a word
      notify "$(order_message "$MODEL" "$JOB_NOTE" "$outcome" "$rc" "$line" "${job_timeout:-$RUN_TIMEOUT}")"
    elif [ "$outcome" = blocked ] && [ "$MODEL" = "$MODEL_HARD" ]; then
      if ! waits_for_user "$line"; then notify "[fix 러너] $MODEL 로도 막힌 지시서: $JOB_NOTE - blocked 폴더 확인 필요"; fi
    elif [ "$outcome" = blocked ]; then
      if ! waits_for_user "$line"; then new_order="$(file_followup blocked "$job_id" "$FOLLOWUP_FILE" "$MODEL_HARD" "$line" "$logf")" || new_order=""; fi
    elif [ "$outcome" = ok ]; then
      if [ -n "$auto" ] && [ -n "$auto_src" ] && [ "$(order_field "$FIX_ORDERS_DIR/done/$(basename "$order_file")" kind)" = blocked ]; then unblock_job "$STATE_DIR" "$auto_src"; fi
      new_order="$(file_followup defect "$job_id" "$FOLLOWUP_FILE" "$MODEL_HARD" "$line" "$logf")" || new_order=""
    fi
    [ -n "$new_order" ] && fix_log "후속 지시서 생성: $(basename "$new_order") - $(order_field "$new_order" title)"
    if [ "$outcome" = usage_limit ]; then
      # Wait here as well: when the session's limit is stricter than the runner's budget, the same job would start again at once.
      n="$(fail_count "$STATE_DIR/consecutive_usage_stops" fail)"
      fix_log "사용량 때문에 중단(막힘으로 기록하지 않음, 연속 ${n}회) - ${IDLE_WAIT}s 뒤 다시 잡는다"
      [ "$n" -eq 3 ] && notify "[fix 러너] 사용량 때문에 연속 ${n}회 중단: $JOB_NOTE - 러너 예산과 세션 상한이 맞는지 확인 필요"
      sleep "$IDLE_WAIT"
      continue
    fi
    fail_count "$STATE_DIR/consecutive_usage_stops" ok >/dev/null
    if [ "$outcome" = ok ]; then
      fail_count "$STATE_DIR/consecutive_blocked" ok >/dev/null
      fail_count "$STATE_DIR/consecutive_failures" ok >/dev/null
      fail_count "$STATE_DIR/consecutive_test_failures" ok >/dev/null
    elif [ "$outcome" = test_fail ]; then
      n="$(fail_count "$STATE_DIR/consecutive_test_failures" fail)"
      if [ "$n" -ge "$MAX_TEST_FAILS" ]; then
        fix_log "테스트 ${n}회 연속 실패 - 러너 정지"
        notify "[fix 러너 정지] 테스트 ${n}회 연속 실패($JOB_NOTE) - 로그: $logf"
        exit 6
      fi
    elif [ "$outcome" = blocked ]; then
      n="$(fail_count "$STATE_DIR/consecutive_blocked" fail)"
      if [ "$n" -ge "$MAX_BLOCKED" ]; then     # different jobs all blocked: a tool or permission problem, or work for a person
        fix_log "연속 ${n}개 일이 막힘 - 러너 정지"
        notify "[fix 러너 정지] 서로 다른 일 ${n}개가 연속으로 막힘(마지막 $JOB_NOTE) - 사유: $STATE_DIR/blocked_jobs.tsv"
        exit 7
      fi
    else
      n="$(fail_count "$STATE_DIR/consecutive_failures" fail)"
      if [ "$n" -ge "$MAX_FAILS" ]; then
        fix_log "연속 ${n}회 실패 - 러너 정지"
        notify "[fix 러너 정지] 연속 ${n}회 실패(마지막 $JOB_NOTE, rc=$rc) - 로그: $logf"
        exit 5
      fi
    fi
    sleep "$PAUSE"
  done
}

main "$@"
exit $?
