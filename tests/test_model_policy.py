"""Model assignment, escalation, hold and cost records (fin2/verification/model_policy.py, scripts/runner_models.json).

No database, no model. Run: pytest tests/test_model_policy.py
"""
from __future__ import annotations

import copy
import json
import subprocess
from datetime import datetime

import pytest

from fin2.verification import model_policy as mp


def cfg_with_candidates() -> dict:
    cfg = copy.deepcopy(mp.load_config())
    for t in cfg["tasks"].values():
        if "candidate" in t:
            t["active"] = "candidate"
    return cfg


def test_shipped_config_keeps_the_present_behaviour():
    # nothing is switched on before the 40-sample comparison: same models as before, no --effort flag
    got = {name: mp.pick(name, []) for name in mp.load_config()["tasks"]}
    assert {n: p["model"] for n, p in got.items()} == {
        "finding": "haiku", "recheck": "sonnet", "full": "sonnet", "full_note": "sonnet", "full_biz": "sonnet",
        "batch_close": "sonnet", "new_triage": "sonnet",
        "rule_design": "opus", "ops_script": "sonnet"}
    assert all(p["effort"] is None and not p["escalated"] and not p["hold"] for p in got.values())


def test_current_assignment_never_escalates():
    assert mp.pick("finding", [{"outcome": "incomplete"}])["model"] == "haiku"


def test_candidate_escalates_once_then_holds():
    cfg = cfg_with_candidates()
    first = mp.pick("finding", [{"outcome": "incomplete"}], cfg=cfg)
    assert (first["model"], first["effort"], first["escalated"], first["hold"]) == ("sonnet", "medium", True, False)
    again = mp.pick("finding", [{"outcome": "incomplete"}, {"outcome": "timeout", "escalated": True}], cfg=cfg)
    assert again["hold"] and not again["escalated"]


def test_ops_script_escalates_after_two_failures():
    cfg = cfg_with_candidates()
    assert mp.pick("ops_script", [{"outcome": "test_fail"}], cfg=cfg)["model"] == "sonnet"
    assert mp.pick("ops_script", [{"outcome": "test_fail"}] * 2, cfg=cfg)["model"] == "opus"


def test_order_model_wins_and_drops_a_foreign_effort():
    cfg = cfg_with_candidates()
    p = mp.pick("ops_script", [], model="opus", cfg=cfg)
    assert (p["model"], p["effort"]) == ("opus", None)
    assert mp.pick("ops_script", [], model="sonnet", cfg=cfg)["effort"] == "high"


def test_grouping_needs_the_active_candidate_and_a_clean_history():
    assert mp.pick("finding", [])["group"] == 1                  # shipped config: one slot per session
    cfg = cfg_with_candidates()
    assert mp.pick("finding", [], cfg=cfg)["group"] == 4
    assert mp.pick("finding", [{"outcome": "timeout"}], cfg=cfg)["group"] == 1
    assert mp.pick("finding", [{"outcome": "not_reached"}], cfg=cfg)["group"] == 4      # never started: no failure
    assert mp.pick("full", [], cfg=cfg)["group"] == 1


@pytest.mark.parametrize("task,group", [("full", 2), ("finding", 5), ("finding", 0)])
def test_config_refuses_other_groups(tmp_path, task, group):
    cfg = mp.load_config()
    cfg["tasks"][task]["candidate"]["group"] = group
    f = tmp_path / "c.json"
    f.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(ValueError):
        mp.load_config(f)


def test_grouped_run_records_its_share(tmp_path, monkeypatch):
    monkeypatch.setenv("TJ_RUNNER_COSTS", str(tmp_path / "runs.jsonl"))
    log = tmp_path / "run.json"
    log.write_text(json.dumps({"total_cost_usd": 0.08, "duration_ms": 80_000, "usage": {"output_tokens": 40}}))
    rec = mp.record(runner="verify", task="finding", key="k", outcome="passed", model="haiku", effort=None, log=log,
                    share=4)
    assert (rec["cost_usd"], rec["seconds"], rec["output_tokens"], rec["group"]) == (0.02, 20, 10, 4)


def test_config_refuses_effort_on_haiku(tmp_path):
    cfg = mp.load_config()
    cfg["tasks"]["finding"]["candidate"] = {"model": "haiku", "effort": "low"}
    f = tmp_path / "c.json"
    f.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(ValueError):
        mp.load_config(f)


def test_task_names():
    assert mp.fix_task("close") is None
    assert mp.fix_task("finish") == "batch_close"
    assert mp.fix_task("new") == "new_triage"
    assert mp.fix_task("resume") == "new_triage"
    assert mp.fix_task("order", origin="ops", order_model="sonnet") == "ops_script"
    assert mp.fix_task("order", origin="auto", order_model="opus") == "rule_design"
    assert [mp.verify_task(r) for r in ("findings", "recheck", "zero_rows", "full:audit")] == [
        "finding", "recheck", "full", "full"]
    # the table scopes have their own switch, so report and note can be turned on separately
    assert [mp.verify_task("full:audit", s) for s in ("note", "biz")] == ["full_note", "full_biz"]


def test_evidence_signature_changes_with_reload_and_issue_state():
    base = {"filings": [{"rcept_no": "1", "load_seq": 3, "status": "pending"}],
            "open_issues": [{"issue_id": 7, "status": "fixed"}]}
    sig = mp.evidence_signature(base)
    reloaded = copy.deepcopy(base)
    reloaded["filings"][0]["load_seq"] = 4
    reopened = copy.deepcopy(base)
    reopened["open_issues"][0]["status"] = "reopened"
    assert len({sig, mp.evidence_signature(reloaded), mp.evidence_signature(reopened)}) == 3


def test_record_history_hold_and_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("TJ_RUNNER_COSTS", str(tmp_path / "runs.jsonl"))
    log = tmp_path / "run.json"
    log.write_text(json.dumps({"total_cost_usd": 0.5, "duration_ms": 61_000,
                               "usage": {"input_tokens": 3, "output_tokens": 9}}), encoding="utf-8")
    now = datetime(2026, 12, 27, 8, 0)
    for evidence, outcome in (("a", "incomplete"), ("b", "incomplete"), ("b", "deferred")):
        rec = mp.record(runner="verify", task="full", key="k", outcome=outcome, model="sonnet", effort=None,
                        log=log, evidence=evidence, now=now)
    assert (rec["cost_usd"], rec["seconds"], rec["output_tokens"], rec["effort"]) == (0.5, 61, 9, "default")
    assert len(mp.history("k")) == 3
    assert mp.held(mp.history("k", "b"))
    assert not mp.held(mp.history("k", "c"))       # new evidence: checked again
    s = mp.summary_24h(now=now)
    assert s["full"]["runs"] == 3 and s["full"]["inconclusive"] == 3
    assert "해결 이슈당 $0.75" in mp.cost_lines(s, 2)[0]
    assert mp.cost_lines({}, 0) == ["비용: 기록 없음"]


def test_only_the_recent_unbroken_failures_count():
    now = datetime(2026, 12, 27, 8, 0)
    old = {"outcome": "blocked", "at": "2026-12-01 00:00:00"}
    ok = {"outcome": "ok", "at": "2026-12-27 01:00:00"}
    new = {"outcome": "blocked", "at": "2026-12-27 02:00:00"}
    limit = {"outcome": "usage_limit", "at": "2026-12-27 03:00:00"}
    assert mp.recent_failures([old], hours=72, now=now) == []
    assert mp.recent_failures([new, ok], hours=72, now=now) == []
    assert mp.recent_failures([ok, new, limit], hours=72, now=now) == [new]


@pytest.mark.parametrize("script", ["fix_runner.sh", "verify_runner.sh"])
def test_runner_scripts_parse(script):
    # the runners re-exec themselves after a pull: a syntax error would stop the unattended operation
    r = subprocess.run(["bash", "-n", str(mp.ROOT / "scripts" / script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_a_test_run_does_not_write_the_operation_records(monkeypatch):
    monkeypatch.delenv("TJ_RUNNER_COSTS", raising=False)
    assert mp.costs_path() is None
