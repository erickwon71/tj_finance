"""Verification tool faults must not turn into verdicts (2026-12-26):
- the source storage is down -> nothing is recorded, nothing fails for good;
- a filing drawn for the 1% model audit stays drawn when a new tool version compares it again;
- an issue is not closed when the machine did not really compare the filing."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("psycopg2")
import collector.db as cdb  # noqa: E402
from fin2.tests.test_verification_machine import (  # noqa: E402,F401
    CORP, R_BAD, R_OK, _kv, _sql, as_role, engines)
from fin2.verification import machine_pass, ops, scope_issues, source_files  # noqa: E402
from fin2.verification import machine_pass_scope as mps  # noqa: E402
from fin2.verification.source_files import SourceUnavailable  # noqa: E402

DOWN = "/Volumes/no_such_volume_vtest/raw/x.xml"


class FakeBiz:
    """Stands in for machine_biz: the test sets the version and the result."""
    def __init__(self, version="t1", verdict="clean", findings=(), counts=None):
        self.TOOL_VERSION, self.verdict, self.findings = version, verdict, list(findings)
        self.counts = counts or {"db_tables": 1}

    @staticmethod
    def Result(verdict="clean", counts=None, findings=None):
        return SimpleNamespace(verdict=verdict, counts=counts or {}, findings=findings or [])

    def compare_filing(self, conn, rcept, path, max_findings=None):
        return self.Result(self.verdict, dict(self.counts), list(self.findings))


CELL = {"kind": "cell", "table_ord": 0, "row": 1, "col": 1, "db": "10", "src": "11", "label": "행",
        "header": "당기"}


@pytest.fixture
def scope_env(engines, as_role, monkeypatch):
    def _use(role):
        as_role(role)
        for mod in (mps, cdb):
            monkeypatch.setattr(mod, "engine", engines[role])

    _use("admin")
    ops.init_era("2015+")
    ops.init_scope_era("biz", "2015+")
    _sql(engines, "UPDATE verification.scope_progress_filings SET status='pending', verified_at=NULL WHERE scope='biz'")
    _sql(engines, "DELETE FROM verification.scope_machine_checks")
    _sql(engines, f"SELECT verification.refresh_scope_slot('biz', '{CORP}', 2024, 'FY')")
    _sql(engines, "UPDATE verification.progress SET corp_rank = 1")
    _use("verify")
    return _use


def _biz(engines, rcept=R_OK):
    st = _sql(engines, "SELECT status FROM verification.scope_progress_filings WHERE scope='biz' AND rcept_no=:r",
              {"r": rcept})[0][0]
    ck = _sql(engines, "SELECT tool_version, verdict, audit FROM verification.scope_machine_checks "
                       "WHERE scope='biz' AND rcept_no=:r", {"r": rcept})
    return st, tuple(ck[0]) if ck else None


# ---- storage --------------------------------------------------------------------------------------------------

def test_resolve_tells_missing_file_from_missing_storage(tmp_path):
    f = tmp_path / "a.xml"
    f.write_text("x")
    assert source_files.resolve(str(f)) == str(f)
    assert source_files.resolve(str(tmp_path / "b.xml")) is None      # storage fine, file absent
    with pytest.raises(SourceUnavailable):
        source_files.resolve(DOWN)
    assert not source_files.store_available(str(tmp_path / "empty_mount"))
    (tmp_path / "empty_mount").mkdir()
    assert not source_files.store_available(str(tmp_path / "empty_mount"))   # unmounted mount point


def test_scope_pass_records_nothing_while_the_storage_is_down(engines, scope_env, monkeypatch):
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz())
    old = _sql(engines, "SELECT rcept_no, file_path FROM download_tasks")
    _sql(engines, "UPDATE download_tasks SET file_path = :p", {"p": DOWN})
    try:
        out = mps.run("biz")
        assert out["storage_down"] == 1 and out["checked"] == 0
        assert _biz(engines) == ("pending", None)                     # no 'no_source' verdict
    finally:
        for r, p in old:
            _sql(engines, "UPDATE download_tasks SET file_path = :p WHERE rcept_no = :r", {"p": p, "r": r})
    assert mps.run("biz")["clean"] >= 1                                 # taken up again once it is back


def test_report_pass_stops_without_retry_penalty_while_the_storage_is_down(engines, as_role):
    as_role("admin")
    ops.init_era("2015+")
    old = _sql(engines, "SELECT rcept_no, file_path FROM download_tasks")
    _sql(engines, "DELETE FROM verification.machine_checks WHERE rcept_no = :r", {"r": R_OK})
    _sql(engines, "UPDATE verification.progress_filings SET status='pending' WHERE rcept_no = :r", {"r": R_OK})
    _sql(engines, f"SELECT verification.refresh_slot('{CORP}', 2024, 'FY')")
    _sql(engines, "UPDATE download_tasks SET file_path = :p", {"p": DOWN})
    as_role("verify")
    try:
        out = machine_pass.run(log=lambda _m: None)
        assert out["storage_down"] and out["slots"] == 0
        assert _sql(engines, "SELECT max(retry_count), count(*) FILTER (WHERE status IN ('blocked','in_progress')) "
                             "FROM verification.progress")[0] == (0, 0)
        assert _sql(engines, "SELECT count(*) FROM verification.machine_checks WHERE verdict='no_source'")[0][0] == 0
    finally:
        for r, p in old:
            _sql(engines, "UPDATE download_tasks SET file_path = :p WHERE rcept_no = :r", {"p": p, "r": r})


def test_reload_defers_a_filing_while_the_storage_is_down(engines, monkeypatch):
    from contextlib import contextmanager

    class _S:                      # the one query _reload_note makes before it opens the file
        def execute(self, *_a, **_k):
            return SimpleNamespace(fetchone=lambda: SimpleNamespace(
                file_path=DOWN, corp_code=CORP, fiscal_year=2024, fiscal_period="FY", report_type="annual"))

    @contextmanager
    def _sess():
        yield _S()

    monkeypatch.setattr(cdb, "get_session", _sess)
    for fn in (ops._reload_note, ops._reload_biz):
        with pytest.raises(OSError):                 # batch_reload turns an OSError into 'deferred'
            fn(R_OK, "t")


# ---- audit draw -------------------------------------------------------------------------------------------------

def test_scope_audit_draw_survives_a_new_tool_version_until_reviewed(engines, scope_env, monkeypatch):
    _kv(engines, "machine.audit_pct", "100")
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t1"))
    mps.run("biz")
    assert _biz(engines) == ("pending", ("t1", "clean", True))
    _kv(engines, "machine.audit_pct", "0")                                 # a second draw would never pick it
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t2"))
    mps.run("biz")
    assert _biz(engines) == ("pending", ("t2", "clean", True))
    # reviewed, then reloaded: the draw is used up
    _sql(engines, "UPDATE verification.scope_progress_filings SET verified_at = now() WHERE scope='biz'")
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t3"))
    mps.run("biz")
    assert _biz(engines) == ("passed", ("t3", "clean", False))


def test_report_audit_draw_survives_a_new_check(engines, as_role):
    _kv(engines, "machine.audit_pct", "0")
    _sql(engines, "UPDATE verification.progress_filings SET status='pending', verified_at=NULL WHERE rcept_no=:r",
         {"r": R_OK})
    _sql(engines, "DELETE FROM verification.machine_checks WHERE rcept_no = :r", {"r": R_OK})
    _sql(engines, "INSERT INTO verification.machine_checks (rcept_no, load_seq, tool_version, verdict, audit, "
                  "checked_at) SELECT :r, load_seq, 'old', 'clean', true, now() "
                  "FROM verification.filing_loads WHERE rcept_no = :r", {"r": R_OK})
    _sql(engines, f"SELECT verification.refresh_slot('{CORP}', 2024, 'FY')")
    as_role("verify")
    machine_pass.run(log=lambda _m: None)
    assert _sql(engines, "SELECT c.audit, c.tool_version, f.status FROM verification.machine_checks c "
                         "JOIN verification.progress_filings f USING (rcept_no) WHERE rcept_no = :r",
                {"r": R_OK})[0] == (True, machine_pass.mc.TOOL_VERSION, "pending")


# ---- recheck / retriage -------------------------------------------------------------------------------------------

@pytest.fixture
def fixed_issue(engines, scope_env, monkeypatch):
    _sql(engines, "DELETE FROM biz_section_tables WHERE rcept_no = :r", {"r": R_OK})
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t1", "mismatch", [CELL]))
    items = scope_issues.findings_to_items("biz", [CELL], "[machine t1]")
    iid, = scope_issues.register("biz", R_OK, items)
    yield iid
    _sql(engines, "ALTER TABLE verification.issues DISABLE TRIGGER USER")

    _sql(engines, "UPDATE verification.issues SET status = 'closed' WHERE issue_id = :i", {"i": iid})
    _sql(engines, "ALTER TABLE verification.issues ENABLE TRIGGER USER")


def _force(engines, iid, status):
    _sql(engines, "ALTER TABLE verification.issues DISABLE TRIGGER USER")
    _sql(engines, "UPDATE verification.issues SET status = :s WHERE issue_id = :i", {"s": status, "i": iid})
    _sql(engines, "ALTER TABLE verification.issues ENABLE TRIGGER USER")


@pytest.mark.parametrize("verdict", ["no_structure", "error"])
def test_recheck_and_retriage_leave_issues_alone_when_nothing_was_compared(engines, fixed_issue, monkeypatch, verdict):
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t2", verdict))
    r = scope_issues.retriage("biz")
    assert (r["closed"], r["not_compared"]) == (0, 1)
    _force(engines, fixed_issue, "fixed")
    r = scope_issues.recheck("biz")
    assert r["closed"] == [] and r["not_compared"] == [fixed_issue]
    assert _sql(engines, "SELECT status FROM verification.issues WHERE issue_id=:i", {"i": fixed_issue}) == [("fixed",)]


def test_recheck_reads_the_full_finding_list(engines, fixed_issue, monkeypatch):
    """The finding of the issue sits behind the per-filing cap: with a cut list it looked gone."""
    many = [{**CELL, "row": n, "label": f"r{n}"} for n in range(2, 12)] + [CELL]

    class Cut(FakeBiz):
        def compare_filing(self, conn, rcept, path, max_findings=5):
            return self.Result("mismatch", {}, many if max_findings is None else many[:max_findings])

    monkeypatch.setitem(mps.MODULES, "biz", Cut("t2"))
    _force(engines, fixed_issue, "fixed")
    r = scope_issues.recheck("biz", dry_run=True)
    assert r["reopened"] == [fixed_issue] and r["closed"] == []


def test_recheck_closes_when_the_finding_is_gone(engines, fixed_issue, monkeypatch):
    monkeypatch.setitem(mps.MODULES, "biz", FakeBiz("t2", "clean"))
    _force(engines, fixed_issue, "fixed")
    assert scope_issues.recheck("biz", dry_run=True)["closed"] == [fixed_issue]


@pytest.mark.parametrize("mod", ["machine_note", "machine_biz"])
def test_compare_cap_can_be_lifted(mod):
    import importlib
    import inspect
    m = importlib.import_module(f"fin2.verification.{mod}")
    assert inspect.signature(m.compare_filing).parameters["max_findings"].default == m.MAX_FINDINGS
