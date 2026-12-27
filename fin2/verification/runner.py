"""Bookkeeping for scripts/verify_runner.sh (one `claude -p` run = one slot).

The shell loop owns process control (timeout, sleep, STOP file); this module owns every
decision that needs the DB: what the run achieved, whether to retry, whether to back off
for the usage budget, whether to stop the loop.

Budget knobs live in verification.kv so the pilot can tune them without a code change:
  runner.slots_per_window  (default 12)  runs per rolling 5-hour window
  runner.weekly_slots      (default none) runs per rolling 7 days, set after the pilot
  runner.full_model_hours  (default none = any time) local hours 'START-END' (e.g. '22-8')
                           in which full-model (sonnet) slots may run; outside them the runner
                           only takes finding-confirmation (haiku) slots. Pro plan, 2026-11-17:
                           docs/plans/pro_plan_budget_policy_2026-11-17.md
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from sqlalchemy import text

from collector.db import engine
from fin2.verification import ops
from fin2.verification.ops import Slot, _Tx
from fin2.verification.session_info import parser_commit, worktree_name

DEFAULTS = {"runner.slots_per_window": "12", "runner.weekly_slots": "",
            "runner.full_model_hours": ""}
FAIL_OUTCOMES = ("error", "timeout", "incomplete", "blocked")
STOP_AFTER_CONSECUTIVE_FAILS = 3
NOTIFY = Path.home() / ".claude" / "notify" / "telegram.sh"
_LIMIT_RE = re.compile(r"(usage limit|limit reached|rate limit|resets? )", re.I)
_EPOCH_RE = re.compile(r"\|(\d{10})\b")
# 2026-09-26: ~14 parallel Bash calls in one turn tripped dontAsk mode into denying every
# further Bash call (including read-only `vq.py show`) for the rest of that run — the model
# then can't even call `vq.py done`. Not a data problem, so it must not burn a retry or count
# toward the consecutive-failure stop (docs/qa/handoff_2026-09-26_full_automation.md §2).
# ★The model's own summary paraphrases the denial instead of always quoting the literal tool
# error, in wording that keeps drifting (English, Korean, "don't ask mode" mentioned or not —
# runs 393/394/407/408/409 same day). A text regex chases an open-ended paraphrase space and
# will keep missing new phrasings. The reliable signal is the *structured* `permission_denials`
# array Claude Code itself attaches to the result JSON (see `finish()`) — this regex is now
# only a fallback for the rare case that field is empty but the text still names the error.
_BASH_DENIED_RE = re.compile(r"permission to use bash has been denied|don't ask mode", re.I)
# 2026-10-26: with the Chrome extension disconnected a session cannot do a web-view comparison,
# registers nothing and hands the slot back as pending -> finish() classified it `deferred` (no
# retry penalty, no stop) and the loop claimed the same slot again: 21 runs / ~$9.5 in 2 hours.
# The verify prompt makes the session print this marker on its own line when two consecutive
# Chrome calls fail; the text fallback covers the wording the model used before the marker existed.
CHROME_MARKER = "[CHROME_UNAVAILABLE]"
# The marker only counts as a whole line: a summary that merely mentions it ("I did not print
# [CHROME_UNAVAILABLE] because Chrome was alive") must not stop the runner (false stops 2026-11-20/22).
_CHROME_DOWN_RE = re.compile(r"^\s*\[CHROME_UNAVAILABLE\]\s*$|Chrome 확장이 연결되지 않|Chrome 을 쓸 수 없",
                             re.MULTILINE)
STOP_FILE = NOTIFY.parent / "STOP_VERIFY"
# 2026-11-24: Chrome was killed twice (memory pressure) and the runner stayed stopped for 6 hours
# until the user reconnected it. `open -a "Google Chrome"` brings the extension back by itself
# (tested twice that day: reconnected in 5-60 s), so a chrome_down run first relaunches Chrome and
# lets the loop retry; only CHROME_STOP_AFTER consecutive chrome_down runs stop the runner.
CHROME_STOP_AFTER = 3
CHROME_RELAUNCH_WAIT_S = 30


def chrome_unavailable(result_text: str) -> bool:
    """True when the session reported that it could not use the Chrome extension."""
    return bool(_CHROME_DOWN_RE.search(result_text or ""))


def chrome_relaunch() -> bool:
    """Start Google Chrome (a no-op beyond focusing it when it is already running) and wait
    CHROME_RELAUNCH_WAIT_S for the extension to reconnect. True when the open command succeeded.
    No-op under pytest."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    import time
    try:
        rc = subprocess.run(["open", "-a", "Google Chrome"], capture_output=True, timeout=30).returncode
    except (OSError, subprocess.SubprocessError):
        return False
    time.sleep(CHROME_RELAUNCH_WAIT_S)
    return rc == 0


def _write_stop_file(reason: str) -> None:
    """Make the shell loop and the machine daemon's runner autostart stay down until the user
    removes the file (both already honour it). No-op under pytest."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
        # "auto:" tells an automatic stop apart from the user's (scripts/ops_lib.sh)
        STOP_FILE.write_text("auto: " + reason + "\n", encoding="utf-8")
    except OSError:
        pass


def _kv(conn, key: str) -> str:
    v = conn.execute(text("SELECT value FROM verification.kv WHERE key = :k"),
                     {"k": key}).scalar()
    return v if v is not None else DEFAULTS.get(key, "")


_USAGE_PROBE = Path.home() / ".claude/plugins/cache/claude-dashboard/claude-dashboard"


def usage_probe() -> dict:
    """Claude account usage from the installed claude-dashboard plugin (latest version):
    {fiveHourPercent, sevenDayPercent, fiveHourReset, sevenDayReset}, or {} if unavailable."""
    try:
        scripts = sorted(_USAGE_PROBE.glob("*/dist/check-usage.js"),
                         key=lambda p: [int(x) if x.isdigit() else x
                                        for x in re.split(r"[.]", p.parts[-3])])
        if not scripts:
            return {}
        out = subprocess.run(["node", str(scripts[-1]), "--json"], capture_output=True,
                             text=True, timeout=30)
        c = (json.loads(out.stdout) or {}).get("claude") or {}
        return {} if c.get("error") else c
    except Exception:  # noqa: BLE001 — bookkeeping only, never block a run
        return {}


def usage_snapshot() -> tuple[float | None, float | None]:
    """(5-hour %, 7-day %) of the Claude account, or (None, None) if the probe is missing."""
    c = usage_probe()
    return c.get("fiveHourPercent"), c.get("sevenDayPercent")


# Weekly ceiling relaxation near the reset, for the runners only (user decision 2026-12-27; the 98%
# step of 2026-11-23 is gone): unused weekly budget is lost at the reset, so the ceiling rises to 95%
# with 24 hours left.
# (hours left at most, ceiling) — never lowers the ceiling the reserve/safety formula gave.
WEEKLY_RELAX_STEPS = ((24, 95.0),)


def pace_wait(c: dict, *, max_5h: float, reserve_7d: float, safety_7d: float,
              now=None) -> tuple[int, str | None]:
    """Seconds to wait under measured-usage pacing (design §11), and why.

    The limits live in verification.kv. Plan is Pro; the user raised the limits on 2026-11-22:
    max_5h 93, reserve_7d 0, safety_7d 10 (weekly ceiling 90%). The first Pro values were
    8/40/60/10 (docs/plans/pro_plan_budget_policy_2026-11-17.md).

    - 5-hour window: at or above max_5h percent, wait for its reset (the rest of the window
      belongs to the interactive / fix sessions).
    - Weekly: keep a reserve for the fix + interactive sessions proportional to the time left
      in the week: stop at `100 - reserve_7d x remaining_fraction - safety_7d`. Early in the
      week the runner stops well before the limit; near the reset the ceiling rises toward
      100 - safety. Within the last 24 hours the ceiling is at least 95% (WEEKLY_RELAX_STEPS).
      Unlike an elapsed-time pace line this does not idle the runner for days
      because of usage that happened earlier in the week (pilot day: 58% used at 30% elapsed).
    Missing data never blocks (the usage_limit handling is the backstop).
    """
    from datetime import datetime, timedelta, timezone

    now = now or datetime.now(timezone.utc)

    def _ts(v):
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None

    five, seven = c.get("fiveHourPercent"), c.get("sevenDayPercent")
    five_reset, seven_reset = _ts(c.get("fiveHourReset")), _ts(c.get("sevenDayReset"))
    if five is not None and five >= max_5h and five_reset:
        return max(60, int((five_reset - now).total_seconds())), f"5h {five}% >= {max_5h}%"
    if seven is not None and seven_reset:
        remaining = max(0.0, (seven_reset - now).total_seconds()) / timedelta(days=7).total_seconds()
        ceiling = 100 - reserve_7d * min(1.0, remaining) - safety_7d
        hours_left = max(0.0, (seven_reset - now).total_seconds()) / 3600
        for limit_h, relaxed in WEEKLY_RELAX_STEPS:
            if hours_left <= limit_h:
                ceiling = max(ceiling, relaxed)
                break
        if seven >= ceiling:
            return 1800, f"7d {seven}% >= ceiling {ceiling:.1f}%"
    return 0, None


def hours_wait(spec: str, now=None) -> int:
    """Seconds until local time is inside the hour window `spec`, 0 when it already is.

    `spec` is 'START-END' in whole local hours, END exclusive; START > END wraps midnight
    ('22-8' = 22:00-07:59). Empty or malformed means no restriction (never blocks).
    """
    from datetime import datetime, timedelta

    try:
        a, b = (int(x) for x in str(spec).strip().split("-"))
    except ValueError:
        return 0
    if not (0 <= a <= 23 and 0 <= b <= 24) or a == b:
        return 0
    now = now or datetime.now()
    h = now.hour
    inside = (a <= h < b) if a < b else (h >= a or h < b)
    if inside:
        return 0
    start = now.replace(hour=a, minute=0, second=0, microsecond=0)
    if start <= now:
        start += timedelta(days=1)
    return max(60, int((start - now).total_seconds()))


def full_model_gate(now=None) -> dict:
    """Whether a full-model slot may run now (kv runner.full_model_hours)."""
    with engine.connect() as conn:
        spec = _kv(conn, "runner.full_model_hours")
    return {"hours": spec or None, "wait_seconds": hours_wait(spec, now)}


def start(slot: Slot, model: str | None, scope: str = "report") -> int:
    five, seven = usage_snapshot()
    with _Tx() as conn:
        return conn.execute(text("""
            INSERT INTO verification.runner_runs
                (worktree, corp_code, fiscal_year, fiscal_period, model, git_head,
                 usage_5h_start, usage_7d_start, scope)
            VALUES (:w, :c, :y, :p, :m, :g, :u5, :u7, :sc) RETURNING run_id"""),
            {"w": worktree_name(), **slot.params(), "m": model,
             "g": parser_commit(), "u5": five, "u7": seven, "sc": scope}).scalar_one()


def _slot_status(scope: str, slot: Slot):
    if scope == "report":
        return ops.slot_status(slot)
    from fin2.verification import scope_review
    return scope_review.slot_status(scope, slot)


def _release(scope: str, slot: Slot, *, failed: bool, note: str | None = None) -> dict:
    if scope == "report":
        return ops.release(slot, failed=failed, note=note)
    from fin2.verification import scope_review
    return scope_review.release(scope, slot, failed=failed, note=note)


def budget_state() -> dict:
    """How long the loop must wait before the next run (0 = go)."""
    with engine.connect() as conn:
        per_window = int(_kv(conn, "runner.slots_per_window") or 12)
        weekly = _kv(conn, "runner.weekly_slots")
        runs_5h, oldest_5h = conn.execute(text("""
            SELECT count(*), min(started_at) FROM verification.runner_runs
            WHERE started_at > now() - interval '5 hours'
              AND coalesce(outcome, '') NOT IN ('usage_limit', 'tool_denied')""")).fetchone()
        wait = 0
        if runs_5h >= per_window:
            wait = conn.execute(text(
                "SELECT greatest(0, extract(epoch FROM :t + interval '5 hours' - now()))::bigint"),
                {"t": oldest_5h}).scalar_one()
        runs_7d = conn.execute(text("""
            SELECT count(*) FROM verification.runner_runs
            WHERE started_at > now() - interval '7 days'
              AND coalesce(outcome, '') NOT IN ('usage_limit', 'tool_denied')""")).scalar_one()
        if weekly and runs_7d >= int(weekly):
            wait = max(wait, 3600)
        limited_until = conn.execute(text("""
            SELECT value FROM verification.kv WHERE key = 'runner.limited_until'""")).scalar()
        if limited_until:
            wait = max(wait, conn.execute(text(
                "SELECT greatest(0, extract(epoch FROM CAST(:t AS timestamptz) - now()))::bigint"),
                {"t": limited_until}).scalar_one())
        pace = _kv(conn, "runner.pace_mode") == "on"
        max_5h = float(_kv(conn, "runner.max_5h_pct") or 70)
        reserve_7d = float(_kv(conn, "runner.reserve_7d_pct") or 40)
        safety_7d = float(_kv(conn, "runner.safety_7d_pct") or 5)
        # Pilot: stop by itself after N measured runs (runs with a usage snapshot), so the
        # un-throttled pilot cannot drain the weekly limit unnoticed.
        target = _kv(conn, "runner.stop_after_measured_runs")
        measured = conn.execute(text("""
            SELECT count(*) FROM verification.runner_runs
            WHERE usage_7d_start IS NOT NULL AND ended_at IS NOT NULL""")).scalar_one()
    stop = bool(target) and measured >= int(target)
    pace_reason = None
    if pace and not stop:
        pw, pace_reason = pace_wait(usage_probe(), max_5h=max_5h, reserve_7d=reserve_7d,
                                    safety_7d=safety_7d)
        wait = max(wait, pw)
    return {"wait_seconds": int(wait), "pace": pace, "pace_reason": pace_reason,
            "runs_5h": runs_5h, "slots_per_window": per_window,
            "runs_7d": runs_7d, "weekly_slots": weekly or None,
            "measured_runs": measured, "stop_after": int(target) if target else None,
            "stop": stop}


def _parse_log(log: Path) -> dict:
    try:
        raw = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"_raw": ""}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"_raw": raw[-4000:]}
    except json.JSONDecodeError:
        return {"_raw": raw[-4000:]}


def _notify(msg: str) -> None:
    # Belt and braces: a test run must never message the user.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    if NOTIFY.exists():
        rc = subprocess.run([str(NOTIFY), msg[:190]], capture_output=True, timeout=30).returncode
        # Same log the Notification hook writes, so "which process sent this?" is answerable.
        from datetime import datetime
        with (NOTIFY.parent / "sent.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%m-%d %H:%M:%S}  runner    {'sent' if rc == 0 else 'queued'} "
                     f"{msg[:190]}\n")


# Slots a grouped session never got to: no exit code of their own, not a result (finish() skips them in the
# consecutive-failure count; their outcome column says 'deferred', the only no-penalty value the table allows).
_NOT_REACHED_SQL = "(outcome = 'deferred' AND exit_code IS NULL)"


def finish_group(run_ids: list[int], log: Path, exit_code: int) -> list[dict]:
    """finish() for every slot of one grouped session, in the order it worked through them. The first slot left
    unfinished takes the failure; the ones after it are handed back without a retry penalty, so one broken
    session counts as one failure."""
    out, broken = [], False
    for rid in run_ids:
        res = _hand_back(rid, log, len(run_ids)) if broken else None
        res = res or finish(rid, log, exit_code, share=len(run_ids))
        broken = broken or res["outcome"] not in ("passed", "has_issues", "deferred")
        out.append(res)
    return out


def _hand_back(run_id: int, log: Path, share: int) -> dict | None:
    """Close the run of a slot the session did not reach; None when the slot has a verdict after all."""
    with engine.connect() as conn:
        run = conn.execute(text("SELECT * FROM verification.runner_runs WHERE run_id = :r"),
                           {"r": run_id}).mappings().one()
    slot, scope = Slot(run["corp_code"], run["fiscal_year"], run["fiscal_period"]), run.get("scope") or "report"
    status = _slot_status(scope, slot)
    if status not in ("pending", "in_progress"):
        return None
    if status == "in_progress":
        _release(scope, slot, failed=False)
    data = _parse_log(log)
    with _Tx() as conn:
        conn.execute(text("""
            UPDATE verification.runner_runs
               SET ended_at = now(), outcome = 'deferred', log_path = :l, cost_usd = :c
             WHERE run_id = :r"""),
            {"r": run_id, "l": str(log), "c": (data.get("total_cost_usd") or 0) / share or None})
    return {"run_id": run_id, "slot": str(slot), "outcome": "not_reached", "stop": False, "sleep_until": None}


def group_members(leader: Slot, size: int) -> list[dict]:
    """Claim up to size - 1 more slots of the leader's company for the same session: [{slot, evidence}].

    Only slots like the leader: findings to confirm (no re-check, no full comparison) and no earlier failure on the
    same evidence - such a slot runs alone. A slot another session took meanwhile is left out."""
    from fin2.verification import model_policy as mp
    with engine.connect() as conn:
        ready = ops._model_ready_sql() if ops.machine_gate_on(conn) else "TRUE"
        rows = conn.execute(text(f"""
            SELECT p.corp_code, p.fiscal_year, p.fiscal_period FROM verification.progress p
            WHERE p.corp_code = :c AND NOT (p.fiscal_year = :y AND p.fiscal_period = :p)
              AND {ops.CLAIMABLE_SQL} AND {ready}
            ORDER BY p.era_rank, p.fiscal_year DESC, {ops._PERIOD_ORDER} DESC"""), leader.params()).fetchall()
    out: list[dict] = []
    for row in rows:
        if len(out) >= size - 1:
            break
        slot = Slot(*row)
        if model_for(slot)[1] != "findings":
            continue
        sig = mp.evidence_signature(ops.slot_detail(slot))
        if mp.recent_failures(mp.history(f"verify:report:{slot}", sig)):
            continue
        try:
            ops.claim(slot)
        except ops.VqError:
            continue
        out.append({"slot": str(slot), "evidence": sig})
    return out


def finish(run_id: int, log: Path, exit_code: int, share: int = 1) -> dict:
    """Classify a finished run, repair slot state if the session did not, decide on stop.
    `share` = slots the session handled (finish_group): cost and tokens are divided by it."""
    with engine.connect() as conn:
        run = conn.execute(text("SELECT * FROM verification.runner_runs WHERE run_id = :r"),
                           {"r": run_id}).mappings().one()
    slot = Slot(run["corp_code"], run["fiscal_year"], run["fiscal_period"])
    scope = run.get("scope") or "report"
    data = _parse_log(log)
    result_text = str(data.get("result") or data.get("_raw") or "")
    usage = data.get("usage") or {}
    status = _slot_status(scope, slot)
    # in a group the exit code belongs to the session: a slot it had already finished keeps its result
    settled = share > 1 and status != "in_progress"

    if exit_code == 124 and not settled:
        outcome = "timeout"
    elif _LIMIT_RE.search(result_text) and data.get("is_error", True) and status == "in_progress":
        outcome = "usage_limit"
    elif (data.get("permission_denials") or _BASH_DENIED_RE.search(result_text)) \
            and status == "in_progress":
        outcome = "tool_denied"
    elif chrome_unavailable(result_text) and status in ("pending", "in_progress"):
        outcome = "chrome_down"
    elif status == "passed":
        outcome = "passed"
    elif status == "has_issues":
        outcome = "has_issues"
    elif status == "blocked":
        outcome = "blocked"
    elif (exit_code != 0 or data.get("is_error")) and not settled:
        outcome = "error"
    elif status == "pending":
        # The session called `vq.py done` and handed the slot back: its fixed issues were
        # re-checked and closed, but the filings need a fresh machine comparison (the reload
        # made the old one stale) which only the machine can do. Waiting for it is not a failure.
        outcome = "deferred"
    else:
        outcome = "incomplete"

    sleep_until = None
    if outcome == "deferred":
        pass    # slot is already pending; no retry penalty, not counted as a failure
    elif outcome == "chrome_down":
        # Not the slot's fault: no retry penalty. Re-claiming it would fail the same way, so
        # the loop stops (STOP_VERIFY also keeps the daemon's autostart away) until the user
        # has the extension connected again and removes the file.
        if status == "in_progress":
            _release(scope, slot, failed=False, note=f"runner run {run_id}: chrome_down")
    elif outcome == "tool_denied":
        # Not the slot's fault either: release without a retry penalty, no back-off needed
        # (each `claude -p` run starts a fresh process, so the next run is unaffected).
        _release(scope, slot, failed=False, note=f"runner run {run_id}: tool_denied")
    elif outcome == "usage_limit":
        # Not the slot's fault: release without a retry penalty and back off.
        _release(scope, slot, failed=False, note=None)
        m = _EPOCH_RE.search(result_text)
        with _Tx() as conn:
            sleep_until = conn.execute(text(
                "SELECT CASE WHEN CAST(:e AS bigint) IS NOT NULL THEN to_timestamp(CAST(:e AS bigint)) "
                "ELSE now() + interval '30 minutes' END"),
                {"e": m.group(1) if m else None}).scalar_one()
            conn.execute(text("""
                INSERT INTO verification.kv (key, value, updated_at)
                VALUES ('runner.limited_until', :v, now())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"""),
                {"v": sleep_until.isoformat()})
    elif outcome in ("timeout", "error", "incomplete"):
        # The session did not finish the slot: count a retry (blocked after MAX_RETRIES).
        if status == "in_progress":
            res = _release(scope, slot, failed=True, note=f"runner run {run_id}: {outcome}")
        else:
            with _Tx(evidence=f"runner run {run_id}: {outcome}") as conn:
                res = {"status": conn.execute(text(f"""
                    UPDATE verification.{"progress" if scope == "report" else "scope_progress"}
                       SET retry_count = retry_count + 1,
                           status = CASE WHEN retry_count + 1 >= :mx AND status = 'pending'
                                         THEN 'blocked' ELSE status END,
                           updated_at = now()
                     WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
                       {"" if scope == "report" else "AND scope = :sc"}
                    RETURNING status"""), {**slot.params(), "mx": ops.MAX_RETRIES,
                                           **({} if scope == "report" else {"sc": scope})}).scalar()}
        if res.get("status") == "blocked":
            outcome = "blocked"

    five, seven = usage_snapshot()

    def part(v):
        return v if v is None or share == 1 else v / share if isinstance(v, float) else round(v / share)

    with _Tx() as conn:
        conn.execute(text("""
            UPDATE verification.runner_runs
               SET ended_at = now(), exit_code = :x, outcome = :o, log_path = :l,
                   num_turns = :t, input_tokens = :i, output_tokens = :ot, cost_usd = :c,
                   usage_5h_end = :u5, usage_7d_end = :u7
             WHERE run_id = :r"""),
            {"r": run_id, "x": exit_code, "o": outcome, "l": str(log), "u5": five, "u7": seven,
             "t": part(data.get("num_turns")),
             "i": part((usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                       + (usage.get("cache_creation_input_tokens") or 0) or None),
             "ot": part(usage.get("output_tokens")), "c": part(data.get("total_cost_usd"))})
        last = [r[0] for r in conn.execute(text(f"""
            SELECT outcome FROM verification.runner_runs
            WHERE worktree = :w AND outcome IS NOT NULL AND NOT {_NOT_REACHED_SQL}
              AND outcome NOT IN ('usage_limit', 'tool_denied')
            ORDER BY run_id DESC LIMIT :n"""),
            {"w": run["worktree"], "n": STOP_AFTER_CONSECUTIVE_FAILS}).fetchall()]

    if outcome == "chrome_down":
        down_in_a_row = len(last) >= CHROME_STOP_AFTER and all(o == "chrome_down" for o in last[:CHROME_STOP_AFTER])
        if not down_in_a_row:
            # The slot was released without a penalty; relaunch Chrome and let the loop retry.
            _notify(f"[verify 러너] Chrome 연결 끊김 - 자동 실행 시도 ({slot} run {run_id})")
            chrome_relaunch()
            return {"run_id": run_id, "slot": str(slot), "outcome": outcome, "stop": False,
                    "sleep_until": None}
        _write_stop_file(f"chrome_down run {run_id} {slot}: reconnect the Claude-in-Chrome "
                         f"extension, then remove this file and restart the runner")
        _notify(f"[verify 러너 정지] Chrome 자동 실행 {CHROME_STOP_AFTER}회 실패 - {slot} run {run_id}. "
                f"연결 복구 후 ~/.claude/notify/STOP_VERIFY 삭제하고 러너 재시작")
        return {"run_id": run_id, "slot": str(slot), "outcome": outcome, "stop": True,
                "sleep_until": None}

    if len(last) >= 2 and last[1] == "chrome_down" and outcome not in ("usage_limit", "tool_denied"):
        _notify(f"[verify 러너] Chrome 자동 복구 성공 - 러너 계속 ({slot} run {run_id})")

    stop = (len(last) == STOP_AFTER_CONSECUTIVE_FAILS
            and all(o in FAIL_OUTCOMES for o in last))
    if stop:
        _notify(f"[verify 러너 정지] 연속 {STOP_AFTER_CONSECUTIVE_FAILS}회 실패({','.join(last)}) "
                f"— 마지막 {slot} run {run_id}. 로그 {log.name}")
    return {"run_id": run_id, "slot": str(slot), "outcome": outcome, "stop": stop,
            "sleep_until": sleep_until.isoformat() if sleep_until else None}


# Model per slot (2026-10-09 A/B on real slots, docs/verification/model_parity_2026-10-09.md):
# confirming machine findings (verify_prompt "발견 확인") gave identical results on Haiku and
# Sonnet; a full comparison (audit draw, no usable source XML) or a re-check of fixed issues makes
# the model read whole tables and compute identities itself, where Haiku varied between runs.
FINDING_MODEL_DEFAULT = "haiku"
FULL_MODEL_DEFAULT = "sonnet"


def model_for(slot: Slot, finding_model: str = FINDING_MODEL_DEFAULT,
              full_model: str = FULL_MODEL_DEFAULT, scope: str = "report") -> tuple[str, str]:
    """(model, reason) for one claimed slot."""
    from fin2.verification import ops
    if scope != "report":
        from fin2.verification import scope_review
        return scope_review.model_for(scope, slot, finding_model, full_model)
    d = ops.slot_detail(slot)
    if ops.recheck_list(slot):
        return full_model, "recheck"
    for f in d["filings"]:
        if f["status"] != "pending" or f.get("machine_verdict") is None or not f.get("machine_current"):
            continue
        if not f.get("scope_rows"):
            return full_model, "zero_rows"
        if f.get("machine_audit") or f["machine_verdict"] in ("no_source", "no_structure", "error"):
            return full_model, f"full:{'audit' if f.get('machine_audit') else f['machine_verdict']}"
    return finding_model, "findings"
