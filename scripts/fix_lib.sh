#!/bin/bash
# Shared shell functions of the unattended fix operation (fix_runner.sh, reload_worker.sh, ops_status.sh).
# Design: docs/plans/verification_workflow_orchestration_2026-12-20.md  (sourced, never executed)
#
# Everything that decides "what to do next" lives here as plain functions so tests/test_fix_lib.py can run
# them against fixture JSON and a temp orders directory, without a database, a model or Telegram.

# Orders live OUTSIDE git and are shared by every worktree through an absolute path.
FIX_ORDERS_DIR="${FIX_ORDERS_DIR:-/Users/taejin/Project/tj_finance/logs/fix_orders}"
# Pre-approved reload range (user decision 2026-12-20, CLAUDE.local.md): note/biz scope, at most this many filings.
FIX_APPROVED_RELOAD_MAX="${FIX_APPROVED_RELOAD_MAX:-20000}"

fix_log() { printf '%s  %s\n' "$(date '+%m-%d %H:%M:%S')" "$*"; }

# ---- orders --------------------------------------------------------------------------------------------------

# order_field FILE KEY -> value of "KEY: value" in the YAML-ish front matter (first block between '---' lines).
order_field() {
  awk -v k="$2" '
    NR == 1 && $0 != "---" { exit }
    NR > 1 && $0 == "---" { exit }
    NR > 1 { i = index($0, ":"); if (i > 0 && substr($0, 1, i - 1) == k) { v = substr($0, i + 1); sub(/^[ \t]+/, "", v); sub(/[ \t]+$/, "", v); print v; exit } }
  ' "$1"
}

# batch_status ID -> status text of a fix batch of any scope ("" when the lookup failed or the batch does not exist).
# Overridable (tests define their own).
batch_status() { "${VQ[@]}" batch status "$1" 2>/dev/null | jq -r '.status // empty' 2>/dev/null; }

# order_ready FILE -> 0 when its `after_batch_done` condition (if any) holds. An unknown status is NOT "done": the old
# code asked the note queue only and read an empty answer (a report/biz batch, or the DB being down) as finished.
order_ready() {
  local need st
  need="$(order_field "$1" after_batch_done)"
  [ -z "$need" ] && return 0
  st="$(batch_status "$need")"
  [ "$st" = "done" ] || [ "$st" = "abandoned" ]
}

# pick_order [urgent] -> path of the first pending order (by file name) whose condition holds. `urgent` takes only orders
# flagged night_exempt (daily-pipeline recovery): the only ones that come before unfinished batches.
pick_order() {
  local f
  for f in "$FIX_ORDERS_DIR"/pending/*.md; do
    [ -e "$f" ] || continue
    if [ "${1:-}" = urgent ] && [ "$(order_field "$f" night_exempt)" != true ]; then continue; fi
    # an automatic order waits while today's limit is used up; the next order or the queue goes on meanwhile
    if [ "$(order_field "$f" origin)" = auto ] && ! auto_order_allowed "${STATE_DIR:-/nonexistent}"; then continue; fi
    if order_ready "$f"; then printf '%s' "$f"; return 0; fi
  done
  return 1
}

# move_order FILE STATE [NOTE] -> moves pending/running -> STATE (running|done|blocked) and appends a result line.
move_order() {
  local f="$1" state="$2" note="${3:-}" dest
  dest="$FIX_ORDERS_DIR/$state"
  mkdir -p "$dest"
  if [ -n "$note" ]; then printf '\n결과(%s %s): %s\n' "$state" "$(date '+%Y-%m-%d %H:%M')" "$note" >> "$f"; fi
  mv "$f" "$dest/$(basename "$f")"
  printf '%s' "$dest/$(basename "$f")"
}

# ---- one resume for an order that ran out of time ----------------------------------------------------------------
# A job cut off by the time limit is unfinished, not unsolvable: the order goes back to pending once (`resumed: 1`).
# Design: docs/plans/fix_runner_order_timeout_resume_2027-01-01.md
# can_resume_order FILE RC OUTCOME -> 0 for a first timeout of an order
can_resume_order() { [ -n "$1" ] && [ "$2" = 124 ] && [ "$3" = fail ] && [ -z "$(order_field "$1" resumed)" ]; }

# requeue_order FILE PATCH SCRATCH -> marks the order, says what to check first and moves it back to pending
requeue_order() {
  local f="$1" patch="$2" scratch="$3" tmp num
  tmp="$f.tmp"; num="$(basename "$f")"; num="${num%%_*}"
  awk 'NR == 1 && $0 == "---" { print; print "resumed: 1"; next }
       NR == 1 { print "---"; print "resumed: 1"; print "---" }
       { print }' "$f" > "$tmp" && mv "$tmp" "$f"
  {
    printf '\n## 이어받기 (%s 시간 초과로 중단, 이어받기는 한 번뿐)\n' "$(date '+%Y-%m-%d %H:%M')"
    printf -- '- 먼저 확인한다: `git log origin/main..HEAD`(push 안 된 커밋), 이 지시서가 만든 배치의 `vq.py batch status`, `%s/order_%s/progress.md` 와 그 폴더의 중간 결과. 끝난 일은 다시 하지 않는다.\n' "$scratch" "$num"
    if [ -n "$patch" ]; then printf -- '- 커밋 안 된 수정: `%s` (`git apply` 는 쓸 수 없다. Read 로 읽고 Edit/Write 로 옮긴다)\n' "$patch"; fi
    printf -- '- 이번에도 시간 제한이 있다: 오래 걸리는 전수 스캔을 끝까지 기다리지 말고, 확인된 대상으로 재적재를 먼저 요청한 뒤 남은 스캔은 후속 지시서 초안(followup)으로 남긴다.\n'
  } >> "$f"
  move_order "$f" pending "시간 초과, 한 번 이어받는다" >/dev/null
}

# ---- automatic follow-up orders ------------------------------------------------------------------------------
# Two things a Sonnet session leaves behind had nobody to pick them up: a job it could not do (blocked) and a defect it found
# next to its own job. The session writes a draft (FOLLOWUP_FILE); the RUNNER turns it into an order for the stronger model.
# The draft gives title and text only: model, origin and source are set here, so a session cannot raise its own rights.
# One try per blocked job: an automatic order that blocks stays in blocked/ and the user is told.
# TEMPORARY 50 to clear the pending backlog (user decision 2027-01-01); set back to 5 once it is cleared.
FIX_AUTO_ORDERS_PER_DAY="${FIX_AUTO_ORDERS_PER_DAY:-50}"   # the only definition
auto_order_count() { local f; f="$1/auto_orders_$(date +%Y-%m-%d)"; if [ -s "$f" ]; then wc -l < "$f" | tr -d ' '; else printf 0; fi; }
auto_order_allowed() { [ "$(auto_order_count "$1")" -lt "$FIX_AUTO_ORDERS_PER_DAY" ]; }
auto_order_mark() { mkdir -p "$1"; printf '%s\t%s\n' "$(date '+%H:%M:%S')" "$2" >> "$1/auto_orders_$(date +%Y-%m-%d)"; }

# waits_for_user LINE -> 0 when a blocked result names a decision that was asked (a number): the user's answer is what is
# missing there, not a stronger model.
waits_for_user() { printf '%s' "$1" | command grep -Eq '(판단|decision)( *id)? *#?[0-9]+'; }

# order_message MODEL NOTE OUTCOME RC LINE TIMEOUT_S -> the notice for an order that did not end ok. A cut-off
# session (time limit) is not "could not solve it": the work may be nearly done and its edits kept as a patch (order 0033).
order_message() {
  local kept=""
  case "$5" in *"커밋 안 된 수정: "*) kept=", 하던 수정은 패치로 보관됨" ;; esac
  case "$3:$4" in
    fail:124)    printf '[fix 러너] 시간 초과(%s분)로 중단: %s - 못 푼 것이 아니라 끝내지 못함%s. blocked 폴더에서 이어서 할지 확인 필요' "$(( $6 / 60 ))" "$2" "$kept" ;;
    fail:*)      printf '[fix 러너] 결과 없이 끝난 일(rc=%s): %s%s - 지시서 blocked 폴더 확인 필요' "$4" "$2" "$kept" ;;
    test_fail:*) printf '[fix 러너] 테스트 실패로 멈춘 일: %s%s - 지시서 blocked 폴더 확인 필요' "$2" "$kept" ;;
    *)           printf '[fix 러너] %s 재시도로도 못 푼 일: %s - 지시서 blocked 폴더 확인 필요' "$1" "$2" ;;
  esac
}

# job_outcome LINE LOG -> ok | test_fail | blocked | usage_limit | fail. usage_limit = the job was stopped by the account's usage,
# which says nothing about the job: it is not remembered as blocked (72 h), not escalated and not counted as a failure.
# Older wording ("blocked 5시간 사용량 95%(상한 93%)로 ... 중단", 2026-12-31) and a session cut off by the account limit count too.
job_outcome() {
  case "$1" in
    "FIX_RESULT: ok"*|"FIX_RESULT: reload_requested"*) printf ok ;;
    "FIX_RESULT: test_fail"*)  printf test_fail ;;
    "FIX_RESULT: usage_stop"*) printf usage_limit ;;
    "FIX_RESULT: blocked"*)
      if printf '%s' "$1" | command grep -Eq '^FIX_RESULT: blocked.{0,30}사용량.{0,20}([0-9]+ ?%|상한|한도|초과)' && ! waits_for_user "$1"; then printf usage_limit
      else printf blocked; fi ;;
    "") if jq -e '.is_error == true and ((.result // "") | tostring | test("usage limit|limit reached|hit your .*limit"; "i"))' "$2" >/dev/null 2>&1
        then printf usage_limit; else printf fail; fi ;;
    *) printf fail ;;
  esac
}

# next_order_number -> 4 digits, one above the highest number in any state folder
next_order_number() {
  local n
  n="$(ls "$FIX_ORDERS_DIR"/pending "$FIX_ORDERS_DIR"/running "$FIX_ORDERS_DIR"/done "$FIX_ORDERS_DIR"/blocked 2>/dev/null | command grep -Eo '^[0-9]{4}_' | sort -n | tail -1 | tr -d '_')"
  printf '%04d' "$(( 10#${n:-0} + 1 ))"
}

# order_exists KEY VALUE STATE... -> 0 when an automatic order with that front-matter value is in one of the state folders
order_exists() {
  local k="$1" v="$2" st f; shift 2
  for st in "$@"; do
    for f in "$FIX_ORDERS_DIR/$st"/*.md; do
      [ -e "$f" ] || continue
      if [ "$(order_field "$f" origin)" = auto ] && [ "$(order_field "$f" "$k")" = "$v" ]; then return 0; fi
    done
  done
  return 1
}

# file_followup KIND SOURCE DRAFT MODEL RESULT_LINE LOG -> path of the new order; rc 1 when nothing was filed.
#   KIND blocked: the job SOURCE itself. A draft is optional (the result line is used). Not filed twice while one waits or has failed.
#   KIND defect : something else the session found. Needs a draft with a title; the same title is filed once.
file_followup() {
  local kind="$1" src="$2" draft="$3" model="$4" line="$5" log="$6" title="" f
  [ -s "$draft" ] && title="$(order_field "$draft" title | tr -d '\r' | cut -c1-120)"
  if [ "$kind" = defect ]; then
    [ -n "$title" ] || return 1
    order_exists title "$title" pending running "done" blocked && return 1
  else
    [ -n "$title" ] || title="막힌 일 다시 보기: $src"
    order_exists source "$src" pending running blocked && return 1
  fi
  mkdir -p "$FIX_ORDERS_DIR/pending"
  f="$FIX_ORDERS_DIR/pending/$(next_order_number)_auto_${kind}.md"
  {
    printf -- '---\ntitle: %s\nmodel: %s\norigin: auto\nkind: %s\nsource: %s\n---\n\n' "$title" "$model" "$kind" "$src"
    printf '이 지시서는 러너가 자동으로 만들었다(%s). 앞 회차의 조사 내용은 참고이고, 원인은 원문과 코드로 다시 확인한다.\n' "$(date '+%Y-%m-%d %H:%M')"
    printf '앞 회차의 일: %s\n앞 회차의 결과: %s\n앞 회차 로그: %s\n\n' "$src" "$line" "$log"
    if [ -s "$draft" ]; then awk 'NR == 1 && $0 == "---" { fm = 1; next } fm && $0 == "---" { fm = 0; next } !fm' "$draft" | head -c 20000; fi
  } > "$f"
  printf '%s' "$f"
}

# ---- unfinished edits ----------------------------------------------------------------------------------------
# A session that stops half way leaves edits in the worktree; the next job would commit them as its own.
tree_dirty() { [ -n "$(git status --porcelain --untracked-files=no 2>/dev/null)" ]; }
untracked_files() { git ls-files --others --exclude-standard | sort; }

# set_aside_edits DIR UNTRACKED_BEFORE -> path of a patch with every tracked change and every new file since then, and a clean
# tree; rc 1 when there was nothing to save. Nothing is undone unless the patch was written and holds it.
set_aside_edits() {
  local dir="$1" before="$2" new f patch
  new="$(untracked_files | comm -13 "$before" -)"
  { tree_dirty || [ -n "$new" ]; } || return 1
  mkdir -p "$dir"; patch="$dir/unfinished_$(date '+%Y-%m-%d_%H%M%S').patch"
  while IFS= read -r f; do [ -n "$f" ] && git add -N -- "$f"; done <<<"$new"
  git diff --binary HEAD > "$patch" || return 1
  [ -s "$patch" ] && git apply --check -R "$patch" 2>/dev/null || return 1
  git apply -R "$patch" || return 1
  git reset -q
  printf '%s' "$patch"
}

# ---- clock ---------------------------------------------------------------------------------------------------

# ---- queue (JSON from `vq.py fix-queue --json`) --------------------------------------------------------------

# queue_json fails (rc 1, no output) when any scope could not be read: half a queue must not look like an empty one.
# queue_json -> merged JSON of the three scopes: {"batches":[{...,"scope":"note"}], "groups":[{...,"scope":"note"}], "decisions":[...]}
queue_json() {
  local sc out="[]" grp="[]" dec="[]" one
  for sc in report note biz; do
    one="$("${VQ[@]}" fix-queue --json --scope "$sc" 2>/dev/null)" || return 1
    jq -e . >/dev/null 2>&1 <<<"$one" || return 1
    out="$(jq -c --argjson a "$out" --arg sc "$sc" '$a + [.batches[]? | . + {scope: $sc}]' <<<"$one")"
    grp="$(jq -c --argjson a "$grp" --arg sc "$sc" '$a + [.groups[]? | . + {scope: $sc}]' <<<"$one")"
    dec="$(jq -c --argjson a "$dec" '$a + [.decisions[]?]' <<<"$one")"
  done
  jq -nc --argjson b "$out" --argjson g "$grp" --argjson d "$dec" '{batches: $b, groups: $g, decisions: ($d | unique_by(.decision_id))}'
}

# approved_batch_ids JSON -> ids (one per line) of reloading batches with filings left to reload that may run now:
#   * inside the pre-approved range (scope note/biz with n_to_reload <= FIX_APPROVED_RELOAD_MAX, or scope report under 1,000), or
#   * an answered decision `A` is attached to the batch (the user said yes, any size).
approved_batch_ids() {
  jq -r --argjson max "$FIX_APPROVED_RELOAD_MAX" '
    . as $q
    | $q.batches[]
    | select(.status == "reloading" and (.n_to_reload // 0) > 0)
    | select(
        ((.scope == "note" or .scope == "biz") and (.n_to_reload <= $max))
        or (.scope == "report" and (.n_to_reload < 1000))
        or (.batch_id as $b | [$q.decisions[]? | select(.batch_id == $b and .status == "answered" and .answer_key == "A")] | length > 0))
    | .batch_id' <<<"$1" | sort -n
}

# pick_reload_batch JSON -> lowest approved batch id (empty when none).
pick_reload_batch() { approved_batch_ids "$1" | head -1; }

# finish_batch_ids JSON -> reloading batches whose reload is over: nothing left to reload.
#   "done-only" ones have no `fixing` issues and no failed filing (no model needed); the others need a session:
#   mark-fixed, or a look at why filings failed (a batch used to close silently over them).
finish_done_only_ids() {
  jq -r '.batches[] | select(.status == "reloading" and (.n_to_reload // 0) == 0 and (.n_fixing // 0) == 0 and (.n_failed // 0) == 0) | .batch_id' <<<"$1" | sort -n
}
finish_with_fixing_ids() {
  jq -r '.batches[] | select(.status == "reloading" and (.n_to_reload // 0) == 0 and ((.n_fixing // 0) > 0 or (.n_failed // 0) > 0)) | .batch_id' <<<"$1" | sort -n
}

# answered_batch_ids JSON -> batches that wait on a decision that has been answered and are not reloading yet.
answered_batch_ids() {
  jq -r '.batches[] | select(.status == "waiting_decision" and (.n_answered // 0) > 0) | .batch_id' <<<"$1" | sort -n
}

# new_groups JSON -> "scope error_type n_issues" per line, in work order: report (statements) > biz > note, biggest first.
new_groups() {
  jq -r '({report: 0, biz: 1, note: 2}) as $rank
    | [.groups[]? | select((.n_issues // 0) > 0)] | sort_by([$rank[.scope], -.n_issues])
    | .[] | "\(.scope) \(.error_type) \(.n_issues)"' <<<"$1"
}

# ---- batches left open by a job that was cut off --------------------------------------------------------------
# A job killed by the time limit (or ending without a FIX_RESULT) leaves its batch 'open': no queue rule takes such a batch,
# so it stayed there for good (batch 585, 2026-12-30: fix committed, reload never requested). Only batches of a runner job
# are recorded: an open batch of an interactive session is not the runner's to take.

# record_orphans STATE_DIR SINCE ARG JSON LOG -> records, and prints, the open batches that were created since SINCE
# ('YYYY-MM-DD HH:MM:SS', the job's start) or that are the job's own batch ARG.
record_orphans() {
  local id
  mkdir -p "$1"
  jq -r --arg since "$2" --arg arg "$3" '.batches[] | select(.status == "open" and ((.created_at // "") >= $since or (.batch_id | tostring) == $arg)) | .batch_id' <<<"$4" |
    while read -r id; do
      printf '%s\t%s\n' "$id" "$5" >> "$1/orphan_batches.tsv"
      printf '%s\n' "$id"
    done
}
# orphan_batch_id STATE_DIR JSON -> the first recorded batch that is still open (empty, rc 1, when none)
orphan_batch_id() {
  local id rest open
  [ -s "$1/orphan_batches.tsv" ] || return 1
  open=" $(jq -r '.batches[] | select(.status == "open") | .batch_id' <<<"$2" | tr '\n' ' ') "
  while IFS=$'\t' read -r id rest; do
    case "$open" in *" $id "*) printf '%s' "$id"; return 0 ;; esac
  done < "$1/orphan_batches.tsv"
  return 1
}
orphan_log() { awk -F'\t' -v k="$2" '$1 == k { v = $2 } END { print v }' "$1/orphan_batches.tsv" 2>/dev/null; }
drop_orphan() {   # STATE_DIR ID
  [ -s "$1/orphan_batches.tsv" ] || return 0
  awk -F'\t' -v k="$2" '$1 != k' "$1/orphan_batches.tsv" > "$1/orphan_batches.tmp" && mv "$1/orphan_batches.tmp" "$1/orphan_batches.tsv"
}

# ---- jobs that ended "blocked" ---------------------------------------------------------------------------------
# Every run starts with an empty context, so the runner has to remember what the last one could not do; without this it
# took the same group again until 3 failures stopped it (5 stops on 2026-12-23). A blocked job is left alone for
# FIX_BLOCK_HOURS, or until somebody deletes its line from the file (STATE_DIR/blocked_jobs.tsv: epoch, key, reason).
FIX_BLOCK_HOURS="${FIX_BLOCK_HOURS:-72}"
block_job() { mkdir -p "$1"; printf '%s\t%s\t%s\n' "$(date +%s)" "$2" "$(printf '%s' "$3" | tr '\t\n' '  ')" >> "$1/blocked_jobs.tsv"; }
unblock_job() {   # STATE_DIR KEY: an order solved what blocked the job, so the queue may take it again
  [ -s "$1/blocked_jobs.tsv" ] || return 0
  awk -F'\t' -v k="$2" '$2 != k' "$1/blocked_jobs.tsv" > "$1/blocked_jobs.tmp" && mv "$1/blocked_jobs.tmp" "$1/blocked_jobs.tsv"
}
job_blocked() {
  [ -s "$1/blocked_jobs.tsv" ] || return 1
  awk -F'\t' -v k="$2" -v min="$(( $(date +%s) - FIX_BLOCK_HOURS * 3600 ))" '$2 == k && $1 >= min { hit = 1 } END { exit !hit }' "$1/blocked_jobs.tsv"
}
# first_free STATE_DIR PREFIX  (ids on stdin) -> the first id whose job PREFIX:id is not blocked
first_free() {
  local id
  while read -r id; do
    [ -n "$id" ] || continue
    if ! job_blocked "$1" "$2:$id"; then printf '%s' "$id"; return 0; fi
  done
  return 1
}

# ---- processes -----------------------------------------------------------------------------------------------

# A real reload process: its argv starts with a python interpreter and then `scripts/vq.py batch reload`.
# Anchored on purpose: a plain substring match also hit the fix session (`claude -p ...`), whose prompt lists
# "scripts/vq.py batch reload:*" in its allow list, so the reload worker waited forever behind a fix session.
# "[Pp]ython": the macOS framework build re-execs as ".../Python.app/Contents/MacOS/Python", which a lower-case pattern
# missed, so a running reload was invisible to the guard (2026-12-27). Interpreter options (-u, -I) may come before the script.
RELOAD_PROC_PATTERN='^[^ ]*[Pp]ython[0-9.]*( -[A-Za-z]+)* ([^ ]*/)?scripts/vq\.py batch reload( |$)'

# The verify runner: `bash [path/]scripts/verify_runner.sh`. Anchored for the same reason as FIX_RUNNER_PROC_PATTERN below.
VERIFY_RUNNER_PROC_PATTERN='^(/bin/)?bash (.*/)?scripts/verify_runner\.sh'

# The fix runner itself: `bash [path/]scripts/fix_runner.sh`. Anchored: the fix session's `claude -p` prompt also names
# scripts/fix_runner.sh, and a substring match reported the runner as running while it was stopped.
FIX_RUNNER_PROC_PATTERN='^(/bin/)?bash (.*/)?scripts/fix_runner\.sh'

# The reload worker itself: `bash [path/]scripts/reload_worker.sh`. Anchored for the same reason as FIX_RUNNER_PROC_PATTERN.
RELOAD_WORKER_PROC_PATTERN='^(/bin/)?bash (.*/)?scripts/reload_worker\.sh'

# The verification machine daemon: `bash [path/]scripts/machine_daemon.sh`. Anchored for the same reason as the others.
MACHINE_DAEMON_PROC_PATTERN='^(/bin/)?bash (.*/)?scripts/machine_daemon\.sh'

# reload_running -> 0 when a `vq.py batch reload` runs in ANY worktree (two reloads must never overlap).
reload_running() {
  pgrep -f "$RELOAD_PROC_PATTERN" >/dev/null 2>&1
}

# reload_argvs -> the argv of every running reload, one per line (overridable in tests). ps, not `pgrep -fl`: same
# anchored pattern, but a prompt that spans lines can only match on its own first word.
reload_argvs() { ps -axww -o command= | command grep -E "$RELOAD_PROC_PATTERN"; }

# without_reloading (ids on stdin) -> the ids that no running reload is working on. Only that batch must wait for its reload
# to end: the reload worker runs batches back to back, so "no reload at all" kept finished batches open for 14 hours (513, 515).
without_reloading() {
  local busy id
  busy=" $(reload_argvs | sed -nE 's/.*batch reload +([0-9]+).*/\1/p' | tr '\n' ' ') "
  while read -r id; do
    [ -n "$id" ] || continue
    case "$busy" in *" $id "*) ;; *) printf '%s\n' "$id" ;; esac
  done
}

# consecutive-failure counter kept in a file: fail_count FILE ok|fail -> prints the new count
fail_count() {
  local f="$1" n=0
  [ -e "$f" ] && n="$(cat "$f")"
  if [ "$2" = ok ]; then n=0; else n=$((n + 1)); fi
  printf '%s' "$n" > "$f"
  printf '%s' "$n"
}

# ---- code sync -----------------------------------------------------------------------------------------------

# publish_diverged TEST_CMD... -> 0 when local commits and origin/main were merged, passed the tests and were pushed.
# A fix session may only fast-forward, so a push to main during its job strands its commits (batch 570, 2026-12-29).
# The runner shell joins them, not the model: no session permission changes. Any failure restores the old HEAD.
publish_diverged() {
  local before attempt
  git diff --quiet && git diff --cached --quiet || return 1
  [ "$(git rev-list --count origin/main..HEAD 2>/dev/null || echo 0)" -gt 0 ] || return 1
  before="$(git rev-parse HEAD)"
  for attempt in 1 2 3; do   # main can move again while the tests run
    git fetch -q origin main || return 1
    if ! git merge --no-edit -q origin/main >/dev/null 2>&1; then git merge --abort 2>/dev/null; return 1; fi
    if ! "$@"; then git reset -q --keep "$before"; return 1; fi
    git push -q origin HEAD:main && return 0
    git reset -q --keep "$before"
  done
  return 1
}
