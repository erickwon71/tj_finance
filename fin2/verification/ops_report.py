"""Read-only operation state (note completion, work left per runner, unfinished batches) and the 08:00 operation report.

Used by scripts/ops_ctl.sh health, scripts/ops_lib.sh (verify switch-on) and the morning digest (`vq.py admin send-unsent`).
Design: docs/verification/WORKFLOW.md section 5-0c.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text

from collector.db import engine
from fin2.verification import model_policy

ROOT = Path(__file__).resolve().parents[2]
MAIN_REPO = Path(os.environ.get("TJ_MAIN_REPO", "/Users/taejin/Project/tj_finance"))
NOTIFY_DIR = Path.home() / ".claude" / "notify"
STALE_HOURS = 2
MAX_CHARS = 3800
SCOPES = ("report", "biz", "note")


def note_completion(queue: dict, n_fixing: int, n_open: int) -> dict:
    """Order 0006 item 2: done = no unassigned group, no `fixing` issue, no batch in reload. Held (deferred) issues and
    issues waiting for an automatic withdraw are counted apart; `n_open` (open + reopened) minus the three is `other`."""
    waiting = sum(g["n_issues"] for g in queue["groups"])
    held = sum(h["n"] for h in queue["held"])
    reloading = sum(1 for b in queue["batches"] if b["status"] == "reloading")
    pending_withdraw = queue.get("pending_withdraw", 0)
    return {"waiting": waiting, "waiting_groups": len(queue["groups"]), "fixing": n_fixing, "reloading": reloading,
            "held": held, "pending_withdraw": pending_withdraw, "open": n_open,
            "other": n_open - waiting - held - pending_withdraw,
            "done": not queue["groups"] and n_fixing == 0 and reloading == 0}


def _pending_orders() -> int:
    d = Path(os.environ.get("FIX_ORDERS_DIR", str(MAIN_REPO / "logs" / "fix_orders"))) / "pending"
    return len(list(d.glob("*.md")))


def state() -> dict:
    from fin2.verification import ops
    queues = {sc: ops.fix_queue(sc) for sc in SCOPES}
    status = ops.status()
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT scope, status, count(*) FROM verification.issues
                                    WHERE status <> 'closed' GROUP BY 1, 2""")).fetchall()
        stale = [dict(r) for r in conn.execute(text("""
            SELECT batch_id, scope, status, to_char(since, 'MM-DD HH24:MI') AS since FROM (
                SELECT b.batch_id, b.scope, b.status,
                       greatest(b.updated_at, coalesce((SELECT max(t.updated_at) FROM verification.batch_targets t
                                                        WHERE t.batch_id = b.batch_id), b.updated_at)) AS since
                FROM verification.fix_batches b
                WHERE b.status = 'open'
                   OR (b.status = 'reloading' AND NOT EXISTS (
                           SELECT 1 FROM verification.batch_targets t
                           WHERE t.batch_id = b.batch_id AND t.status IN ('pending', 'deferred')))) x
            WHERE since < now() - make_interval(hours => :h) ORDER BY batch_id"""), {"h": STALE_HOURS}).mappings()]
    counts = {sc: {} for sc in SCOPES}
    for sc, st, n in rows:
        counts[sc][st] = n
    note = note_completion(queues["note"], counts["note"].get("fixing", 0),
                           counts["note"].get("open", 0) + counts["note"].get("reopened", 0))
    batches = [b for q in queues.values() for b in q["batches"]]
    unchecked = sum(status["scopes"][sc]["unchecked"] for sc in SCOPES)
    work = {
        "fix": (_pending_orders() + sum(g["n_issues"] for q in queues.values() for g in q["groups"])
                + sum(1 for b in batches if b["status"] == "reloading" and not b["n_to_reload"] and b["n_fixing"])
                + sum(1 for b in batches if b["status"] == "waiting_decision" and b["n_answered"])),
        "reload": sum(b["n_to_reload"] for b in batches if b["status"] == "reloading"),
        "verify": sum(status["scopes"][sc]["model_ready"] for sc in SCOPES),
        "machine": unchecked + sum(c.get("fixed", 0) for c in counts.values()),
    }
    return {"note": note, "work": work, "stale_batches": stale, "counts": counts,
            "held": {sc: sum(h["n"] for h in q["held"]) for sc, q in queues.items()}}


# ─────────────────────────────── 08:00 report ───────────────────────────────
def activity_24h() -> dict:
    with engine.connect() as conn:
        def pairs(sql: str) -> dict:
            return dict(conn.execute(text(sql)).fetchall())
        events = pairs("""SELECT to_status, count(DISTINCT issue_id) FROM verification.issue_events
                          WHERE at > now() - interval '24 hours' AND to_status IN ('fixed', 'closed', 'reopened')
                          GROUP BY 1""")
        new = conn.execute(text("""SELECT count(*) FROM verification.issues
                                   WHERE created_at > now() - interval '24 hours'""")).scalar_one()
        reloaded = pairs("""SELECT status, count(*) FROM verification.batch_targets
                            WHERE updated_at > now() - interval '24 hours' AND status IN ('done', 'failed')
                            GROUP BY 1""")
        runs = pairs("""SELECT coalesce(outcome, 'running'), count(*) FROM verification.runner_runs
                        WHERE started_at > now() - interval '24 hours' GROUP BY 1""")
        decisions = [r[0] for r in conn.execute(text(
            "SELECT decision_id FROM verification.decisions WHERE status = 'pending' ORDER BY 1"))]
    return {"events": events, "new": new, "reloaded": reloaded, "verify_runs": runs, "decisions": decisions}


def fix_runs_24h(tsv: Path, now: datetime | None = None) -> dict:
    """Result words of the fix runner jobs of the last 24 hours (runs.tsv: time, kind, job, rc, result line)."""
    since = (now or datetime.now()) - timedelta(hours=24)
    out: dict[str, int] = {}
    if not tsv.exists():
        return out
    for line in tsv.read_text(encoding="utf-8", errors="replace").splitlines():
        cols = line.split("\t")
        try:
            at = datetime.strptime(cols[0], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if at < since or len(cols) < 4:
            continue
        last = cols[-1]
        word = last.split()[1] if last.startswith("FIX_RESULT:") and len(last.split()) > 1 else (
            "auto_close" if cols[1] == "close" else "no_result")
        out[word] = out.get(word, 0) + 1
    return out


def _fmt(d: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(d.items())) or "없음"


def format_report(st: dict, act: dict, fix_runs: dict, previous: dict | None, health: str, selftest: str,
                  costs: dict | None = None) -> str:
    lines = [f"[{datetime.now():%m-%d}] 운영 보고 (지난 24시간)",
             f"수정 러너: {_fmt(fix_runs)}",
             f"이슈: 신규 {act['new']}, fixed {act['events'].get('fixed', 0)}, closed {act['events'].get('closed', 0)}, "
             f"reopened {act['events'].get('reopened', 0)}",
             f"재적재: 완료 {act['reloaded'].get('done', 0)}, 실패 {act['reloaded'].get('failed', 0)}필링",
             f"검증 회차: {_fmt(act['verify_runs'])}",
             "남은 이슈(증감):"]
    for sc in SCOPES:
        total = sum(st["counts"][sc].values())
        delta = f"{total - previous[sc]:+d}" if previous and sc in previous else "기록 없음"
        lines.append(f"  {sc} {total} ({delta}), 보류 {st['held'][sc]}")
    n = st["note"]
    lines.append(f"주석 완료 기준: 대기 {n['waiting']}, fixing {n['fixing']}, 재적재 배치 {n['reloading']}"
                 + (" - 충족" if n["done"] else " - 미충족"))
    # resolved = issues that reached fixed or closed in the same 24 hours, whoever paid for them
    lines += model_policy.cost_lines(costs or {}, act["events"].get("fixed", 0) + act["events"].get("closed", 0))
    lines.append("대기 판단: " +(", ".join(f"#{i}" for i in act["decisions"]) or "없음"))
    lines.append(health.strip() or "러너 상태 조회 실패")
    lines.append(f"selftest: {selftest}")
    out = "\n".join(lines)
    return out if len(out) <= MAX_CHARS else out[:MAX_CHARS] + "\n... (이하 생략)"


def _ctl(arg: str, timeout: int) -> tuple[int, str]:
    r = subprocess.run(["bash", str(ROOT / "scripts" / "ops_ctl.sh"), arg], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip()


def build_report(previous: dict | None) -> tuple[str, dict]:
    """(report text, issue totals to keep for the next report)."""
    st = state()
    act = activity_24h()
    runs = fix_runs_24h(MAIN_REPO / ".claude" / "worktrees" / "camp_err_review" / "logs" / "fix_runner" / "runs.tsv")
    try:
        health = _ctl("health", 120)[1]
    except (OSError, subprocess.SubprocessError) as exc:
        health = f"러너 상태 조회 실패: {type(exc).__name__}"
    try:
        rc, out = _ctl("selftest", 300)
        tail = out.splitlines()[-1] if out else ""
        selftest = ("통과 " if rc == 0 else "실패 ") + tail
    except (OSError, subprocess.SubprocessError) as exc:
        selftest = f"실행 실패: {type(exc).__name__}"
    totals = {sc: sum(st["counts"][sc].values()) for sc in SCOPES}
    return format_report(st, act, runs, previous, health, selftest, model_policy.summary_24h()), totals


def send_morning(now: datetime | None = None, notify_dir: Path = NOTIFY_DIR, build=build_report) -> str:
    """Send the report once a day, between 08:00 and 12:00 (the digest runs at 08:00). Returns what happened."""
    now = now or datetime.now()
    if not 8 <= now.hour < 12:
        return "보고 시간 아님"
    keep = notify_dir / "ops_state" / "morning_report.json"
    last = json.loads(keep.read_text(encoding="utf-8")) if keep.exists() else {}
    today = f"{now:%Y-%m-%d}"
    if last.get("date") == today:
        return "오늘 이미 보냄"
    body, totals = build(last.get("totals"))
    r = subprocess.run([str(notify_dir / "telegram.sh"), body], capture_output=True, timeout=60,
                       env={**os.environ, "TELEGRAM_FORCE": "1"})
    # exit 3 = held in the queue: it goes out with the next digest, so it is not built again either
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text(json.dumps({"date": today, "totals": totals}), encoding="utf-8")
    return "보냄" if r.returncode == 0 else "큐에 적립"
