"""Score two arms on the known-answer samples (golden.py): how many planted errors did each miss?

Usage: score.py <round> <golden.json> <task> <current arm> <candidate arm>
  e.g. score.py g1 scripts/verify_sim/golden_2026-12-27.json finding haiku_1 haiku-g4_1
The candidate is adopted only when it misses no more errors than the current arm (order 0007 item 7). Correct samples
are reported (false registrations) but do not decide. A run that never really happened (usage limit, Chrome down,
no output) is not an answer: the result is 'undecided' until it is run again."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

INVALID_RE = re.compile(r"usage limit|limit reached|rate limit|API Error|^\s*\[CHROME_UNAVAILABLE\]\s*$", re.I | re.M)


def norm(s) -> str:
    """Account/column label without what the prompt calls insignificant."""
    s = re.sub(r"\s+", "", str(s or "")).replace(">", "")
    s = re.sub(r"\[(abstract|lineitems|member)\]", "", s, flags=re.I)
    s = re.sub(r"\(주석?\d+[^)]*\)|주\d+", "", s)
    return re.sub(r"^([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.|\d+\.|\(\d+\)|[가-하]\.)", "", s)


def share(run_dir: Path) -> int:
    """Number of slots the session of this run handled (its cost is divided by it)."""
    f = run_dir / "share"
    return int(f.read_text()) if f.exists() else 1


def _leaf(col) -> str:
    return norm(str(col or "").split(" @ ")[0].rsplit(">", 1)[-1])


def caught(sample: dict, actions: list[dict]) -> bool:
    """True when the run reported the planted error."""
    if sample["task"] == "recheck":
        return any(a["act"] == "reopen" for a in actions)
    c = sample["error"]["cell"]
    for a in actions:
        if a["act"] != "issue" or a["rcept"] != sample["rcept_no"]:
            continue
        it = a["item"]
        if (it["basis"], it["statement"]) == (c["basis"], c["statement"]) \
                and norm(re.sub(r"\s*\(#\d+\)$", "", it["account_label"])) == norm(c["label_raw"]) \
                and (c["statement"] != "SCE" or _leaf(it.get("column_label")) == _leaf(c["col_label"])):
            return True
    return False


def false_alarm(sample: dict, actions: list[dict]) -> bool:
    return any(a["act"] in ("issue", "reopen") for a in actions)


def load_run(run_dir: Path) -> tuple[list[dict], float] | None:
    """(actions, cost share) of one run; None when it has to be run again."""
    log = run_dir / "claude.json"
    if not log.exists():
        return None
    meta = None
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines()[::-1]:
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(x, dict) and x.get("type") == "result":
            meta = x
            break
    f = run_dir / "actions.jsonl"
    actions = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
    done = any(a["act"] == "done" for a in actions)
    # a time-out leaves no result line: that is a miss of the arm when it had started to work, not an invalid run
    if meta is None and not actions:
        return None
    if meta and INVALID_RE.search(str(meta.get("result") or "")) and (not done or "[CHROME_UNAVAILABLE]" in meta["result"]):
        return None
    return actions, ((meta or {}).get("total_cost_usd") or 0) / share(run_dir)


def score(samples: list[dict], runs: dict[int, tuple[list[dict], float] | None]) -> dict:
    out = {"errors": 0, "missed": [], "false": [], "unfinished": [], "invalid": [], "cost": 0.0}
    for i, s in enumerate(samples):
        if i not in runs:
            continue
        if runs[i] is None:
            out["invalid"].append(i)
            continue
        actions, cost = runs[i]
        out["cost"] += cost
        if not any(a["act"] == "done" for a in actions):
            out["unfinished"].append(i)
        if s["answer"] == "error":
            out["errors"] += 1
            if not caught(s, actions):
                out["missed"].append(i)
        elif false_alarm(s, actions):
            out["false"].append(i)
    return out


def verdict(current: dict, candidate: dict) -> str:
    """adopt | keep | undecided"""
    if current["invalid"] or candidate["invalid"] or not current["errors"]:
        return "undecided"
    return "adopt" if len(candidate["missed"]) <= len(current["missed"]) else "keep"


def main() -> None:
    rnd, golden, task, *arms = sys.argv[1:6]
    home = Path(os.environ.get("SIM_HOME", "/Users/taejin/Project/tj_finance/logs/verify_sim"))
    samples = json.loads(Path(golden).read_text(encoding="utf-8"))
    got = []
    for arm in arms:
        runs = {i: load_run(home / "runs" / rnd / arm / str(i)) for i, s in enumerate(samples) if s["task"] == task}
        r = score(samples, runs)
        got.append(r)
        print(f"{arm}: 놓친 오류 {len(r['missed'])}/{r['errors']} {r['missed']} · 거짓 등록 {len(r['false'])} {r['false']} · "
              f"미완료 {r['unfinished']} · 비용 ${r['cost']:.2f}")
        for i in r["invalid"]:
            print(f"   다시 실행 필요(폴더를 지우고 run.sh 재실행): {home / 'runs' / rnd / arm / str(i)}")
    v = verdict(*got)
    print({"adopt": f"판정: 바꿔도 된다 — {task} 의 active 를 candidate 로", "keep": "판정: 기존 설정 유지(오류를 더 놓침)",
           "undecided": "판정 불가: 실행되지 않은 표본이 있다"}[v])


if __name__ == "__main__":
    main()
