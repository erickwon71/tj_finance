"""Which model/effort a runner job uses, and what each job cost (both runners).

The assignment lives in scripts/runner_models.json. Every run is appended to one JSON-lines file shared by the
worktrees (logs/runner_costs/runs.jsonl of the main repository); escalation, the "no new evidence" hold and the
08:00 cost section are all read from it. No database schema is involved.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "scripts" / "runner_models.json"
MAIN_REPO = Path(os.environ.get("TJ_MAIN_REPO", "/Users/taejin/Project/tj_finance"))
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# A run that ended without a conclusion. 'deferred' counts: a slot handed back with unchanged evidence gets nowhere.
INCONCLUSIVE = ("incomplete", "timeout", "error", "blocked", "deferred", "fail", "test_fail")
HOLD_AFTER = 2
MAX_GROUP = 4      # slots of one company in one verify session
# results that say nothing about the job itself (not_reached = a grouped slot the session never got to)
NO_INFORMATION = ("usage_limit", "tool_denied", "chrome_down", "not_reached")


def costs_path() -> Path | None:
    env = os.environ.get("TJ_RUNNER_COSTS")
    if env:
        return Path(env)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None     # a test run must never write into the operation records
    return MAIN_REPO / "logs" / "runner_costs" / "runs.jsonl"


def load_config(path: Path | None = None) -> dict:
    cfg = json.loads((path or CONFIG).read_text(encoding="utf-8"))
    for name, task in cfg["tasks"].items():
        if task["active"] not in ("current", "candidate"):
            raise ValueError(f"{name}: active must be current or candidate")
        for side in ("current", "candidate", "escalate"):
            c = task.get(side)
            if c is None:
                continue
            if c.get("effort") is not None and (c["effort"] not in EFFORTS or "haiku" in (c.get("model") or "")):
                raise ValueError(f"{name}.{side}: unsupported model/effort combination")
            if c.get("group", 1) not in range(1, MAX_GROUP + 1) or (c.get("group", 1) > 1 and name != "finding"):
                raise ValueError(f"{name}.{side}: only finding slots are grouped, up to {MAX_GROUP}")
    return cfg


def history(key: str, evidence: str | None = None) -> list[dict]:
    """Earlier records of the same job, oldest first; with `evidence`, only those made on the same evidence."""
    path = costs_path()
    if path is None or not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("key") == key:
            out.append(r)
    if evidence is None:
        return out
    # only the unbroken tail with this evidence: anything new (reload, parser, issue change) starts over
    tail: list[dict] = []
    for r in reversed(out):
        if r.get("evidence") != evidence:
            break
        tail.append(r)
    return tail[::-1]


def recent_failures(past: list[dict], *, hours: int | None = None, now: datetime | None = None) -> list[dict]:
    """The unbroken run of inconclusive results at the end of `past`. A conclusion starts the count over; a usage
    limit or a denied tool says nothing about the job. `hours` limits the age (a fix job key such as
    new:note:extra_row is shared by later batches)."""
    since = f"{(now or datetime.now()) - timedelta(hours=hours):%Y-%m-%d %H:%M:%S}" if hours else ""
    out: list[dict] = []
    for r in reversed(past):
        if r.get("outcome") in NO_INFORMATION:
            continue
        if r.get("outcome") not in INCONCLUSIVE or r.get("at", since) < since:
            break
        out.append(r)
    return out[::-1]


def pick(task: str, past: list[dict], *, model: str | None = None, cfg: dict | None = None) -> dict:
    """{model, effort, timeout_s, group, escalated, hold, task} for one run.

    `past` = earlier runs of this job on the same evidence. `model` = a model a person set on the order: it wins,
    and the configured effort applies only when it is the configured model. Escalation belongs to the new
    assignment, so it happens only when the candidate is active; at most once per job. A job that failed before runs alone (group 1)."""
    t = (cfg or load_config())["tasks"][task]
    active = t["active"] == "candidate"
    base = t[t["active"]]
    out = {"task": task, "model": base["model"], "effort": base.get("effort"),
           "timeout_s": base.get("timeout_s"), "escalated": False, "hold": False}
    failed = recent_failures(past)
    out["group"] = 1 if failed else base.get("group", 1)
    esc = t.get("escalate")
    if active and esc and len(failed) >= esc.get("after_failures", 1):
        if any(r.get("escalated") for r in failed):
            out["hold"] = True      # the stronger combination failed too: never repeat it
        else:
            out.update(model=esc["model"], effort=esc.get("effort"), escalated=True)
    if model and not out["escalated"]:
        if model != out["model"]:
            out["effort"] = None
        out["model"] = model
    return out


def fix_task(kind: str, *, origin: str = "", order_model: str = "") -> str | None:
    """Task name of a fix runner job; None for model-free jobs."""
    if kind == "close":
        return None
    if kind == "finish":
        return "batch_close"
    if kind in ("new", "answered", "resume"):
        return "new_triage"
    if origin == "ops":
        return "ops_script"
    return "rule_design" if order_model == "opus" or origin == "auto" else "ops_script"


def verify_task(reason: str, scope: str = "report") -> str:
    """Task name from the scope and the reason of runner.model_for()."""
    task = {"findings": "finding", "recheck": "recheck"}.get(reason, "full")
    return f"full_{scope}" if task == "full" and scope != "report" else task


def evidence_signature(detail: dict) -> str:
    """Hash of what a slot verdict rests on: the loaded data, the machine result and the issues."""
    filings = [(f.get("rcept_no"), f.get("load_seq"), f.get("machine_tool"), f.get("machine_verdict"), f.get("status"))
               for f in detail.get("filings", [])]
    issues = [(i.get("issue_id"), i.get("status")) for i in detail.get("issues", detail.get("open_issues", []))]
    blob = json.dumps([sorted(map(str, filings)), sorted(map(str, issues))])
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def held(past: list[dict]) -> bool:
    """Two runs on the same evidence without a conclusion: leave the slot until something changes."""
    return len(recent_failures(past)) >= HOLD_AFTER


def record(*, runner: str, task: str, key: str, outcome: str, model: str | None, effort: str | None,
           log: Path | None = None, escalated: bool = False, evidence: str | None = None,
           now: datetime | None = None, share: int = 1) -> dict | None:
    """Append one run; tokens, cost and time come from the `claude -p --output-format json` log.
    `share` = number of slots that session handled: each slot's record carries its part."""
    data: dict = {}
    if log is not None:
        try:
            loaded = json.loads(Path(log).read_text(encoding="utf-8", errors="replace"))
            data = loaded if isinstance(loaded, dict) else {}
        except (OSError, json.JSONDecodeError):
            data = {}
    u = data.get("usage") or {}

    def part(v):
        return v if v is None or share == 1 else round(v / share, 6) if isinstance(v, float) else round(v / share)
    rec = {"at": f"{(now or datetime.now()):%Y-%m-%d %H:%M:%S}", "runner": runner, "task": task, "key": key,
           "model": model, "effort": effort or "default", "escalated": escalated, "outcome": outcome,
           "input_tokens": part(u.get("input_tokens")), "cache_read_tokens": part(u.get("cache_read_input_tokens")),
           "cache_write_tokens": part(u.get("cache_creation_input_tokens")),
           "output_tokens": part(u.get("output_tokens")), "cost_usd": part(data.get("total_cost_usd")),
           "seconds": round(data["duration_ms"] / 1000 / share) if data.get("duration_ms") else None,
           "evidence": evidence}
    if share > 1:
        rec["group"] = share
    path = costs_path()
    if path is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def summary_24h(now: datetime | None = None) -> dict:
    """{task: {runs, cost, escalated, inconclusive}} of the last 24 hours."""
    path = costs_path()
    if path is None or not path.exists():
        return {}
    since = f"{(now or datetime.now()) - timedelta(hours=24):%Y-%m-%d %H:%M:%S}"
    out: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("at", "") < since:
            continue
        t = out.setdefault(r.get("task") or "?", {"runs": 0, "cost": 0.0, "escalated": 0, "inconclusive": 0})
        t["runs"] += 1
        t["cost"] += r.get("cost_usd") or 0
        t["escalated"] += bool(r.get("escalated"))
        t["inconclusive"] += r.get("outcome") in INCONCLUSIVE
    return out


def cost_lines(summary: dict, resolved: int) -> list[str]:
    """The cost section of the 08:00 report."""
    if not summary:
        return ["비용: 기록 없음"]
    total = sum(t["cost"] for t in summary.values())
    runs = sum(t["runs"] for t in summary.values())
    inconclusive = sum(t["inconclusive"] for t in summary.values())
    per = f"${total / resolved:.2f}" if resolved else "해결 이슈 없음"
    lines = [f"비용: ${total:.2f} / {runs}회, 해결 이슈당 {per}, 상향 {sum(t['escalated'] for t in summary.values())}회, "
             f"결론 없음 {inconclusive / runs:.0%}"]
    lines += [f"  {name} ${t['cost']:.2f} ({t['runs']}회)" for name, t in sorted(summary.items())]
    return lines
