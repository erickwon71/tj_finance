"""Note full-comparison samples (order 0011): scripts/verify_sim golden_note, score, vq_shim. No DB, no model."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

SIM = Path(__file__).resolve().parents[1] / "scripts" / "verify_sim"
GOLDEN = json.loads((SIM / "golden_note_2026-12-27.json").read_text(encoding="utf-8"))


def _load(name, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "")          # golden_note.py sets it on import; undone after the test
    spec = importlib.util.spec_from_file_location(f"verify_sim_{name}", SIM / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_golden_set_is_12_correct_and_3_errors_of_each_type():
    assert Counter(s["answer"] for s in GOLDEN) == {"ok": 12, "error": 12}
    assert Counter(s["error"]["type"] for s in GOLDEN if s["error"]) == {
        "prior_row": 3, "missing_row": 3, "extra_table": 3, "value_mismatch": 3}
    assert len({s["slot"].split(":")[0] for s in GOLDEN}) == 24          # one company per sample
    assert [s["answer"] for s in GOLDEN[:3]] == ["ok"] * 3               # stage 1 runs only these
    years = {a: {int(s["slot"].split(":")[1]) for s in GOLDEN if s["answer"] == a} for a in ("ok", "error")}
    assert all(len(y) >= 7 for y in years.values())


def test_scope_prompt_states_current_period_only_for_notes():
    prompt = (SIM.parents[1] / "docs" / "verification" / "verify_prompt_scope.md").read_text(encoding="utf-8")
    assert prompt.count("주석은 당기만 싣는다(R411)") == 1
    assert "`biz` 에는 적용하지 않는다" in prompt
    # the comparison reads the prompt that mkwork.sh copies from the checkout
    assert 'cp "$SRC/docs/verification/"*.md' in (SIM / "mkwork.sh").read_text(encoding="utf-8")
    assert "verify_prompt_scope.md" in (SIM / "run.sh").read_text(encoding="utf-8")


def _row(order, label, value, col=0, seq=7):
    return {"basis": "separate", "table_seq": seq, "row_order": order, "col_index": col, "label_raw": label,
            "col_label": None, "value_won": value, "adecimal": 0, "value_raw": None, "header_hint": None}


def test_plant_each_type(monkeypatch):
    g = _load("golden_note", monkeypatch)
    rows = [_row(0, "A", 12345), _row(1, "B", 222), _row(0, "C", 333, seq=8)]
    at = {"basis": "separate", "table_seq": 7}
    assert g.swap_digits(12345, 1) == 13245 and g.swap_digits(-12345000, 1000) == -13245000
    assert g.swap_digits(12345, 1000) is None
    bad = g.plant(rows, {"type": "value_mismatch", **at, "row_order": 0, "col_index": 0, "db_value": 13245})
    assert [r["value_won"] for r in bad] == [13245, 222, 333] and rows[0]["value_won"] == 12345
    assert [r["label_raw"] for r in g.plant(rows, {"type": "missing_row", **at, "row_order": 1})] == ["A", "C"]
    prior = g.plant(rows, {"type": "prior_row", **at, "cells": [_row(2, "A", 999)]})
    assert [r["value_won"] for r in prior] == [12345, 222, 999, 333]
    mixed = g.plant(rows, {"type": "extra_table", **at}, donor=[_row(0, "X", 5, seq=40)])
    assert [(r["label_raw"], r["table_seq"]) for r in mixed] == [("X", 7), ("C", 8)]
    with pytest.raises(ValueError):
        g.plant(rows, {"type": "missing_row", **at, "row_order": 9})


def _issue(sample, **kw):
    e = sample["error"]
    item = {"table_ref": str(e["table_seq"]), "basis": e["basis"], "account_label": e["label"], **kw}
    return {"act": "issue", "rcept": sample["rcept_no"], "item": item}


def test_score_note_errors(monkeypatch):
    sc = _load("score", monkeypatch)
    by_type = {s["error"]["type"]: s for s in GOLDEN if s["error"]}
    for kind, s in by_type.items():
        assert sc.caught(s, [_issue(s)]), kind
        assert not sc.caught(s, [_issue(s, table_ref="99999")]), kind
        assert sc.caught(s, [_issue(s, account_label="other")]) == (kind == "extra_table"), kind


def test_saving_below_10_percent_keeps_the_current_setting(monkeypatch):
    sc = _load("score", monkeypatch)
    ok = {"invalid": [], "errors": 2, "missed": []}
    assert sc.verdict(ok, ok, min_saving=0.10, saved=sc.saving(1.0, 0.8)) == "adopt"
    assert sc.verdict(ok, ok, min_saving=0.10, saved=sc.saving(1.0, 0.95)) == "keep"
    assert sc.verdict(ok, ok, min_saving=0.10, saved=sc.saving(1.0, 0)) == "keep"       # cost unknown
    assert sc.verdict(ok, {**ok, "missed": [1]}, min_saving=0.10, saved=0.5) == "keep"
    assert "637슬롯 예상 절감액 $127.40" in sc.saving_line(1.0, 0.8)


def _arm(home, arm, cost, tokens):
    for i in range(3):
        d = home / "runs" / "n1" / arm / str(i)
        d.mkdir(parents=True)
        (d / "claude.json").write_text(json.dumps({"type": "result", "result": "ok", "total_cost_usd": cost,
                                                   "usage": {"output_tokens": tokens}}))
        (d / "actions.jsonl").write_text('{"act": "done"}\n')


@pytest.mark.parametrize("cost,line", [(0.95, "1단계 종료"), (0.5, "1단계 통과")])
def test_stage1_compares_cost_only(tmp_path, cost, line):
    _arm(tmp_path, "sonnet_1", 1.0, 900)
    _arm(tmp_path, "sonnet-medium_1", cost, 400)
    r = subprocess.run([sys.executable, str(SIM / "score.py"), "n1", str(SIM / "golden_note_2026-12-27.json"), "note",
                        "sonnet_1", "sonnet-medium_1", "--stage1"], capture_output=True, text=True,
                       env={**os.environ, "SIM_HOME": str(tmp_path)})
    assert r.returncode == 0, r.stderr
    assert line in r.stdout and "놓친 오류" not in r.stdout and "출력 토큰 400" in r.stdout


def test_shim_takes_the_note_commands(tmp_path):
    slot = "00000001:2024:FY"
    snap, out = tmp_path / "snap" / slot.replace(":", "_"), tmp_path / "out"
    snap.mkdir(parents=True)
    (snap / "detail.json").write_text(json.dumps({"scope": "note", "rcept": "20240101000001", "show": "SHOWN"}))
    env = {**os.environ, "SIM_SNAP": str(snap.parent), "SIM_OUT": str(out), "SIM_SLOT": slot}

    def vq(*args):
        return subprocess.run([sys.executable, str(SIM / "vq_shim.py"), *args], capture_output=True, text=True, env=env)

    assert vq("show", "--scope", "note").stdout.strip() == "SHOWN"
    item = {"table_ref": "3", "basis": "separate", "account_label": "A", "error_type": "extra_row", "evidence": "x"}
    r = vq("issue", "add", "--scope", "note", "--rcept", "20240101000001", "--items", json.dumps([item]))
    assert "이슈 등록 1건" in r.stdout, r.stderr
    assert vq("pass", "--scope", "note", "--rcept", "20240101000001").returncode == 2    # an open issue
    assert vq("done", "--scope", "note").returncode == 0
    acts = [json.loads(x)["act"] for x in (out / "actions.jsonl").read_text().splitlines()]
    assert acts == ["issue", "done"]
