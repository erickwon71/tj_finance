"""Known-answer comparison of verifier arms (scripts/verify_sim: golden, plan, score, vq_shim). No DB, no model."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from collections import Counter
from pathlib import Path

import pytest

SIM = Path(__file__).resolve().parents[1] / "scripts" / "verify_sim"
GOLDEN = json.loads((SIM / "golden_2026-12-27.json").read_text(encoding="utf-8"))


def _load(name, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "")          # golden.py sets it on import; undone after the test
    spec = importlib.util.spec_from_file_location(f"verify_sim_{name}", SIM / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _issue(sample, **kw):
    c = sample["error"]["cell"]
    item = {"basis": c["basis"], "statement": c["statement"], "account_label": c["label_raw"],
            "column_label": c["col_label"] and f"{c['col_label']} @ 2023.12.31", **kw}
    return {"act": "issue", "rcept": sample["rcept_no"], "item": item}


def test_golden_set_is_20_correct_and_20_errors():
    n = Counter((s["task"], s["answer"]) for s in GOLDEN)
    assert n == {("finding", "ok"): 8, ("finding", "error"): 8, ("full", "ok"): 8, ("full", "error"): 8,
                 ("recheck", "ok"): 4, ("recheck", "error"): 4}
    assert len({s["slot"] for s in GOLDEN}) == 40


def test_plan_groups_one_company_and_task(monkeypatch):
    plan = _load("plan", monkeypatch).plan
    assert [len(g) for g in plan(GOLDEN, 4, "finding")] == [4, 4, 4, 4]
    assert all(len({GOLDEN[i]["slot"][:8] for i in g}) == 1 for g in plan(GOLDEN, 4))
    assert len(plan(GOLDEN, 1)) == 40


def test_plant_changes_one_cell_only(monkeypatch):
    g = _load("golden", monkeypatch)
    row = {"statement": "BS", "basis": "separate", "label_raw": "A", "col_label": None, "table_seq": 1, "row_order": 1,
           "col_index": 0, "value_won": 50037120, "value_exact": None}
    rows = [row, {**row, "label_raw": "B", "row_order": 2}]
    cell = {k: row[k] for k in g.CELL}
    assert g.wrong_value(rows, row, "value_mismatch") == 50307120
    bad = g.plant(rows, {"cell": cell, "error_type": "sign_flip", "db_value": -50037120})
    assert [r["value_won"] for r in bad] == [-50037120, 50037120] and rows[0]["value_won"] == 50037120
    assert len(g.plant(rows, {"cell": cell, "error_type": "missing_row", "db_value": None})) == 1
    with pytest.raises(ValueError):
        g.plant(rows[1:], {"cell": cell, "error_type": "sign_flip", "db_value": 1})


def test_score_counts_missed_errors(monkeypatch):
    sc = _load("score", monkeypatch)
    err = next(s for s in GOLDEN if s["task"] == "finding" and s["answer"] == "error")
    sce = next(s for s in GOLDEN if s["answer"] == "error" and s["error"]["cell"]["statement"] == "SCE")
    ok = next(s for s in GOLDEN if s["task"] == "finding" and s["answer"] == "ok")
    done = {"act": "done"}
    assert sc.caught(err, [_issue(err, account_label="  " + err["error"]["cell"]["label_raw"] + " (#2)")])
    assert not sc.caught(err, [_issue(err, account_label="other")])
    assert sc.caught(sce, [_issue(sce)]) and not sc.caught(sce, [_issue(sce, column_label="x>other")])
    samples = [err, ok]
    good = sc.score(samples, {0: ([_issue(err), done], 0.1), 1: ([done], 0.1)})
    miss = sc.score(samples, {0: ([done], 0.1), 1: ([_issue(err), done], 0.1)})
    lost = sc.score(samples, {0: None, 1: ([done], 0.1)})
    assert (good["missed"], miss["missed"], miss["false"], lost["invalid"]) == ([], [0], [1], [0])
    assert [sc.verdict(good, good), sc.verdict(good, miss), sc.verdict(miss, good), sc.verdict(good, lost)] == [
        "adopt", "keep", "adopt", "undecided"]


def test_recheck_error_must_be_reopened(monkeypatch):
    sc = _load("score", monkeypatch)
    s = next(s for s in GOLDEN if s["task"] == "recheck" and s["answer"] == "error")
    assert sc.caught(s, [{"act": "reopen"}]) and not sc.caught(s, [{"act": "close"}])


def test_limit_or_chrome_failure_is_not_an_answer(tmp_path, monkeypatch):
    sc = _load("score", monkeypatch)
    (tmp_path / "claude.json").write_text(json.dumps({"type": "result", "result": "Claude AI usage limit reached"}))
    assert sc.load_run(tmp_path) is None
    (tmp_path / "claude.json").write_text(json.dumps({"type": "result", "result": "ok", "total_cost_usd": 0.4}))
    (tmp_path / "actions.jsonl").write_text('{"act": "done"}\n')
    (tmp_path / "share").write_text("4")
    assert sc.load_run(tmp_path) == ([{"act": "done"}], 0.1)


@pytest.mark.parametrize("script", ["run.sh", "mkwork.sh", "effort_probe.sh"])
def test_scripts_parse(script):
    r = subprocess.run(["bash", "-n", str(SIM / script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
