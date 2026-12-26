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

# pick_order -> path of the first pending order (by file name) whose condition holds.
pick_order() {
  local f
  for f in "$FIX_ORDERS_DIR"/pending/*.md; do
    [ -e "$f" ] || continue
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

# ---- clock ---------------------------------------------------------------------------------------------------

# is_night [HOUR] -> 0 between 22:00 and 08:00 (CLAUDE.md working hours).
is_night() {
  local h="${1:-$(date +%H)}"
  h=$((10#$h))
  [ "$h" -ge 22 ] || [ "$h" -lt 8 ]
}

# night_batch_allowed DIR [DATE] -> 0 when no fix batch ran yet tonight. The night is named by the date it started
# (before 08:00 it still belongs to yesterday's date).
night_key() {
  local h; h=$((10#$(date +%H)))
  if [ "$h" -lt 8 ]; then date -v-1d +%Y-%m-%d 2>/dev/null || date -d yesterday +%Y-%m-%d; else date +%Y-%m-%d; fi
}
night_batch_allowed() { [ ! -e "$1/night_$(night_key)" ]; }
night_batch_mark() { mkdir -p "$1"; : > "$1/night_$(night_key)"; }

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

# ---- jobs that ended "blocked" ---------------------------------------------------------------------------------
# Every run starts with an empty context, so the runner has to remember what the last one could not do; without this it
# took the same group again until 3 failures stopped it (5 stops on 2026-12-23). A blocked job is left alone for
# FIX_BLOCK_HOURS, or until somebody deletes its line from the file (STATE_DIR/blocked_jobs.tsv: epoch, key, reason).
FIX_BLOCK_HOURS="${FIX_BLOCK_HOURS:-72}"
block_job() { mkdir -p "$1"; printf '%s\t%s\t%s\n' "$(date +%s)" "$2" "$(printf '%s' "$3" | tr '\t\n' '  ')" >> "$1/blocked_jobs.tsv"; }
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

# reload_running -> 0 when a `vq.py batch reload` runs in ANY worktree (two reloads must never overlap).
reload_running() {
  pgrep -f 'vq\.py batch reload' >/dev/null 2>&1
}

# consecutive-failure counter kept in a file: fail_count FILE ok|fail -> prints the new count
fail_count() {
  local f="$1" n=0
  [ -e "$f" ] && n="$(cat "$f")"
  if [ "$2" = ok ]; then n=0; else n=$((n + 1)); fi
  printf '%s' "$n" > "$f"
  printf '%s' "$n"
}
