#!/bin/bash
# Start guard for the local PostgreSQL 15 server (launched by the LaunchAgent sh.brew.postgresql@15).
#
# Why: after an unclean shutdown (kernel panic, power loss) postmaster.pid stays behind.
# If its recorded PID now belongs to another process, PostgreSQL refuses to start and
# launchd retries forever. This script removes the stale file ONLY when the recorded PID
# is not a postgres process, then replaces itself with the postgres server (exec).
set -u

DATA_DIR="/opt/homebrew/var/postgresql@15"
PG_BIN="/opt/homebrew/opt/postgresql@15/bin/postgres"
PID_FILE="$DATA_DIR/postmaster.pid"

if [ -f "$PID_FILE" ]; then
  OLD_PID="$(head -n 1 "$PID_FILE" 2>/dev/null | tr -d '[:space:]')"
  OLD_CMD=""
  if [ -n "$OLD_PID" ]; then
    OLD_CMD="$(ps -p "$OLD_PID" -o command= 2>/dev/null)"
  fi
  # Keep the file when its PID is a live postgres process (a real running server).
  if [ -z "$OLD_CMD" ] || ! printf '%s' "$OLD_CMD" | grep -q 'postgres'; then
    echo "$(date '+%Y-%m-%d %H:%M:%S') removing stale postmaster.pid (recorded pid=${OLD_PID:-none}, now: ${OLD_CMD:-not running})"
    rm -f "$PID_FILE"
  fi
fi

exec "$PG_BIN" -D "$DATA_DIR"
