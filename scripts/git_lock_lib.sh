#!/bin/bash
# clear_dead_lock: shared by the unattended runners (sourced, never executed). Waits for a live git process that holds
# this worktree's index.lock and removes a lock nobody owns.
#
# The old rule removed a lock older than 2 min only when NO git process ran anywhere on the machine. Editors and Claude
# sessions run git all the time, so a dead lock could stay for days (camp_run, 2026-12-24 20:33 -> the machine daemon
# stopped and 12,000 filings waited). Now: older than 2 min and no process has the file open -> dead.

# lock_is_dead FILE -> 0 when the lock is older than 2 minutes and no process holds it open.
lock_is_dead() {
  [ -e "$1" ] || return 1
  [ -n "$(find "$1" -mmin +2 2>/dev/null)" ] || return 1
  if lsof -- "$1" >/dev/null 2>&1; then return 1; fi
  # git may close the file before renaming it: an own git process working in THIS worktree still counts as the owner
  local p root; root="$(cd "$(pwd -P)" && git rev-parse --show-toplevel 2>/dev/null)"
  for p in $(pgrep -x git 2>/dev/null); do
    [ "$(lsof -a -p "$p" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')" = "$root" ] && return 1
  done
  return 0
}

# clear_dead_lock [TRIES] [SLEEP_S] -> 0 when no lock is left, 1 when a live one is still there.
clear_dead_lock() {
  local tries="${1:-12}" nap="${2:-15}" lock i
  lock="$(git rev-parse --git-dir)/index.lock"
  for ((i = 0; i < tries; i++)); do
    [ -e "$lock" ] || return 0
    if lock_is_dead "$lock"; then
      printf '%s  죽은 index.lock 제거: %s\n' "$(date '+%m-%d %H:%M:%S')" "$lock"
      rm -f "$lock"; return 0
    fi
    sleep "$nap"
  done
  [ ! -e "$lock" ]
}
