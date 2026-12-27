"""Score two arms on the known-answer samples (golden.py, golden_note.py): how many planted errors did each miss?

Usage: score.py <round> <golden.json> <task> <current arm> <candidate arm> [--stage1]
  e.g. score.py g1 scripts/verify_sim/golden_2026-12-27.json finding haiku_1 haiku-g4_1
The candidate is adopted only when it misses no more errors than the current arm (order 0007 item 7). Correct samples
are reported (false registrations) but do not decide. A run that never really happened (usage limit, Chrome down,
no output) is not an answer: the result is 'undecided' until it is run again.
Task 'note' also needs a saving of 10% of the cost per slot (order 0011). --stage1 compares only cost and output
tokens of the first 3 samples and says whether the other 21 are worth running; it judges no quality."""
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


def _last(label) -> str:
    """Innermost segment of a note row label, normalised."""
    return norm(str(label or "").split(">")[-1]).rstrip("…")


def caught_note(sample: dict, actions: list[dict]) -> bool:
    """An issue on the planted table; for a row or a cell also on the planted row. A mixed-in table counts with
    any issue on it (the reviewer may report it row by row)."""
    e = sample["error"]
    for a in actions:
        if a["act"] != "issue" or a["rcept"] != sample["rcept_no"]:
            continue
        it = a["item"]
        if (str(it.get("table_ref")), it.get("basis")) != (str(e["table_seq"]), e["basis"]):
            continue
        if e["type"] == "extra_table":
            return True
        got, want = _last(it.get("account_label")), _last(e["label"])
        if got and (got == want or (len(got) >= 10 and want.startswith(got))):
            return True
    return False


def caught(sample: dict, actions: list[dict]) -> bool:
    """True when the run reported the planted error."""
    if sample["task"] == "note":
        return caught_note(sample, actions)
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


MIN_SAVING = {"note": 0.10}        # smallest cost saving per slot that justifies a switch (order 0011)
NOTE_SLOTS = 637                   # note slots waiting for a model reviewer (2026-12-27)
STAGE1_SAMPLES = 3


def saving(current_per_slot: float, candidate_per_slot: float) -> float | None:
    """Share of the cost the candidate saves; None when a cost is unknown (a run cut off reports none)."""
    if not current_per_slot or not candidate_per_slot:
        return None
    return 1 - candidate_per_slot / current_per_slot


def verdict(current: dict, candidate: dict, min_saving: float | None = None, saved: float | None = None) -> str:
    """adopt | keep | undecided"""
    if current["invalid"] or candidate["invalid"] or not current["errors"]:
        return "undecided"
    if len(candidate["missed"]) > len(current["missed"]):
        return "keep"
    if min_saving is not None and (saved is None or saved < min_saving):
        return "keep"
    return "adopt"


def output_tokens(run_dir: Path) -> float:
    log = run_dir / "claude.json"
    for line in reversed(log.read_text(encoding="utf-8", errors="replace").splitlines() if log.exists() else []):
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(x, dict) and x.get("type") == "result":
            return ((x.get("usage") or {}).get("output_tokens") or 0) / share(run_dir)
    return 0


def per_slot(runs: dict) -> tuple[float, int]:
    """(cost per slot, number of runs without a cost) of the runs that are answers."""
    valid = [r for r in runs.values() if r is not None]
    unknown = sum(1 for r in valid if not r[1])
    return (sum(r[1] for r in valid) / len(valid) if valid and not unknown else 0.0), unknown


def saving_line(current: float, candidate: float) -> str:
    saved = saving(current, candidate)
    if saved is None:
        return "절감률: 알 수 없음(비용 기록이 없는 회차가 있다)"
    return (f"절감률 {saved:.1%} (슬롯당 ${current:.3f} → ${candidate:.3f}) · {NOTE_SLOTS}슬롯 예상 절감액 "
            f"${(current - candidate) * NOTE_SLOTS:.2f}")


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--stage1"]
    stage1 = len(args) != len(sys.argv[1:])
    rnd, golden, task, *arms = args[:5]
    home = Path(os.environ.get("SIM_HOME", "/Users/taejin/Project/tj_finance/logs/verify_sim"))
    samples = json.loads(Path(golden).read_text(encoding="utf-8"))
    wanted = [i for i, s in enumerate(samples) if s["task"] == task]
    if stage1:
        wanted = wanted[:STAGE1_SAMPLES]
    got, costs = [], []
    for arm in arms:
        folder = home / "runs" / rnd / arm
        runs = {i: load_run(folder / str(i)) for i in wanted}
        r = score(samples, runs)
        cost, unknown = per_slot(runs)
        got.append(r)
        costs.append(cost)
        valid = [i for i in wanted if runs[i] is not None]
        tokens = sum(output_tokens(folder / str(i)) for i in valid) / len(valid) if valid else 0
        quality = "" if stage1 else (f"놓친 오류 {len(r['missed'])}/{r['errors']} {r['missed']} · "
                                     f"거짓 등록 {len(r['false'])} {r['false']} · ")
        print(f"{arm}: {quality}미완료 {r['unfinished']} · 비용 ${r['cost']:.2f} · 슬롯당 ${cost:.3f}"
              f" · 슬롯당 출력 토큰 {tokens:,.0f}" + (f" · 비용 기록 없음 {unknown}건" if unknown else ""))
        for i in r["invalid"]:
            print(f"   다시 실행 필요(폴더를 지우고 run.sh 재실행): {folder / str(i)}")
    print(saving_line(*costs))
    if stage1:
        saved = saving(*costs)
        if any(r["invalid"] for r in got):
            print("판정 불가: 실행되지 않은 표본이 있다")
        elif saved is None or saved < MIN_SAVING.get(task, 0.10):
            print("1단계 종료: 절감률 10% 미만 — 현재 설정 유지, 나머지는 돌리지 않는다")
        else:
            print("1단계 통과: 나머지 21슬롯을 돌린다 (3슬롯으로는 품질을 판정하지 않는다)")
        return
    v = verdict(*got, min_saving=MIN_SAVING.get(task), saved=saving(*costs))
    keep = "판정: 기존 설정 유지(" + ("오류를 더 놓침" if len(got[1]["missed"]) > len(got[0]["missed"])
                                 else "절감률 10% 미만") + ")"
    name = "full_note" if task == "note" else task
    print({"adopt": f"판정: 바꿔도 된다 — {name} 의 active 를 candidate 로", "keep": keep,
           "undecided": "판정 불가: 실행되지 않은 표본이 있다"}[v])


if __name__ == "__main__":
    main()
