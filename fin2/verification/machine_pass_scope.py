"""Machine pass for the table scopes ('biz'; 'note' later): compare, store, pass or leave.

Per pending filing of a scope (scope_progress_filings) without a current check:
- the filing's load stamp is created if missing (ensure_scope_baseline);
- the source is compared with the scope's machine module (machine_biz);
- the result goes to verification.scope_machine_checks at that load_seq;
- clean -> the filing is passed ('<actor>' + machine note); no_structure with nothing stored ->
  skipped; anything else (mismatch, no_source, error) stays pending: findings are turned into
  issues with `vq.py scope issues-json`, a person or the model reviewer decides.
Filings with open issues are left alone. A filing is "current" when its stored check has the
same load_seq and tool_version, so a reload or a new tool version brings it back automatically.
A clean filing is drawn for the model audit (kv machine.audit_pct) and left pending; the model
reviewer is fin2/verification/scope_review.py.
"""
from __future__ import annotations

import json
import random

from sqlalchemy import text

from collector.db import engine
from fin2.verification import machine_biz, machine_note
from fin2.verification import ops, source_files
from fin2.verification.source_files import SourceUnavailable

MODULES = {"biz": machine_biz, "note": machine_note}


def _source_path(conn, rcept: str) -> str | None:
    """Source XML of a filing, preferring the local SD mirror: a stat on the NAS (SMB) costs
    ~0.4 s per file and made the bulk pass IO-bound (measured 2026-10-27, 40 filings/min).
    None = the filing has no source file; raises SourceUnavailable when the storage is down."""
    for (fp,) in conn.execute(text("""
            SELECT CASE WHEN status = 'completed' AND file_type = 'xml' THEN file_path
                        ELSE viewer_xml_path END
            FROM download_tasks
            WHERE rcept_no = :r AND ((status = 'completed' AND file_type = 'xml' AND file_path IS NOT NULL)
                                     OR viewer_xml_path IS NOT NULL)
            ORDER BY id DESC"""), {"r": rcept}).fetchall():
        path = source_files.resolve(fp)
        if path is not None:
            return path
    return None


def compare_source(conn, mod, rcept: str, path: str, **kw):
    """compare_filing with a failure of one file turned into the verdict 'error' - except when the
    storage went away, which is SourceUnavailable (nothing may be recorded for the filing)."""
    try:
        return mod.compare_filing(conn, rcept, path, **kw)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the pass
        if isinstance(exc, OSError):
            source_files.require_store(path)
        return mod.Result(verdict="error", counts={"error": f"{type(exc).__name__}: {exc}"[:300]})


def pending_filings(conn, scope: str, limit: int | None, shard: tuple[int, int] | None) -> list[str]:
    mod = MODULES[scope]
    rows = conn.execute(text("""
        SELECT pf.rcept_no
        FROM verification.scope_progress_filings pf
        JOIN verification.scope_progress p
          ON p.scope = pf.scope AND p.corp_code = pf.corp_code
         AND p.fiscal_year = pf.fiscal_year AND p.fiscal_period = pf.fiscal_period
        LEFT JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
        LEFT JOIN verification.scope_machine_checks mc
               ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
        WHERE pf.scope = :sc AND pf.status = 'pending'
          AND p.status IN ('pending', 'has_issues')
          -- inactive (delisted) corps have no rows on purpose: comparing them would register every source row as missing
          AND NOT EXISTS (SELECT 1 FROM corporations c WHERE c.corp_code = pf.corp_code AND c.is_active = FALSE)
          AND NOT EXISTS (SELECT 1 FROM verification.issues i
                           WHERE i.rcept_no = pf.rcept_no AND i.scope = pf.scope
                             AND i.status <> 'closed')
          AND (mc.rcept_no IS NULL OR sl.rcept_no IS NULL OR mc.load_seq IS DISTINCT FROM sl.load_seq
               OR mc.tool_version <> :tv)
        ORDER BY p.era_rank, p.corp_rank NULLS LAST, pf.fiscal_year DESC, pf.fiscal_period,
                 pf.rcept_no"""), {"sc": scope, "tv": mod.TOOL_VERSION}).fetchall()
    out = [r[0] for r in rows]
    if shard:
        out = [r for r in out if int(r) % shard[1] == shard[0]]
    return out[:limit] if limit else out


def audit_pct(conn) -> float:
    """kv machine.audit_pct (shared with report_lines): share of clean filings the model re-compares."""
    v = conn.execute(text("SELECT value FROM verification.kv WHERE key = 'machine.audit_pct'")).scalar()
    try:
        return float(v) if v is not None else 1.0
    except ValueError:
        return 1.0


def _store_check(conn, rcept: str, scope: str, seq: int, mod, res, audit: bool = False) -> None:
    """Upsert the machine check of a filing at the given load_seq."""
    conn.execute(text("""
        INSERT INTO verification.scope_machine_checks
            (rcept_no, scope, load_seq, tool_version, verdict, audit, counts, findings,
             checked_at, checked_by)
        VALUES (:r, :sc, :s, :v, :d, :a, CAST(:c AS jsonb), CAST(:f AS jsonb), now(),
                verification.actor())
        ON CONFLICT (rcept_no, scope) DO UPDATE SET
            load_seq = EXCLUDED.load_seq, tool_version = EXCLUDED.tool_version,
            verdict = EXCLUDED.verdict, audit = EXCLUDED.audit, counts = EXCLUDED.counts,
            findings = EXCLUDED.findings, checked_at = now(),
            checked_by = verification.actor()"""),
        {"r": rcept, "sc": scope, "s": seq, "v": mod.TOOL_VERSION, "d": res.verdict, "a": audit,
         "c": json.dumps(res.counts, ensure_ascii=False),
         "f": json.dumps(res.findings, ensure_ascii=False, default=str)})


def check_one(rcept: str, scope: str) -> str:
    """Compare one filing and record the result. Returns the verdict (or 'stale')."""
    mod = MODULES[scope]
    with engine.connect() as conn:
        path = _source_path(conn, rcept)
        res = (compare_source(conn, mod, rcept, path) if path is not None
               else mod.Result(verdict="no_source", counts={}))

    with ops._Tx() as conn:
        f = conn.execute(text("""
            SELECT pf.status, pf.corp_code, pf.fiscal_year, pf.fiscal_period,
                   EXISTS (SELECT 1 FROM verification.scope_machine_checks m
                            WHERE m.scope = pf.scope AND m.rcept_no = pf.rcept_no AND m.audit
                              AND m.checked_at > coalesce(pf.verified_at, '-infinity')) AS audit_due
            FROM verification.scope_progress_filings pf
            WHERE pf.scope = :sc AND pf.rcept_no = :r FOR UPDATE"""),
            {"sc": scope, "r": rcept}).mappings().fetchone()
        if f is None or f["status"] != "pending":
            return "stale"
        seq = conn.execute(text("SELECT verification.ensure_scope_baseline(:r, :sc)"),
                           {"r": rcept, "sc": scope}).scalar()
        # A clean filing is drawn for the model's web-view audit with the same share as report_lines
        # (kv machine.audit_pct, default 1%): then it stays pending with the audit flag set.
        # A filing with no stored table has nothing for the model to compare: never draw it.
        # A filing drawn earlier and not reviewed since stays drawn: every new tool version compares the
        # pending filings again, and drawing again let 99% of the sample pass (note: 0 audits left by
        # 2026-12-26 after mn60 -> mn66).
        audit = (res.verdict == "clean" and res.counts.get("db_tables", 1) != 0
                 and (f["audit_due"] or random.random() * 100 < audit_pct(conn)))
        _store_check(conn, rcept, scope, seq, mod, res, audit)
        new_status = None if audit else {"clean": "passed", "no_structure": "skipped"}.get(res.verdict)
        if res.verdict == "no_structure" and res.counts.get("db_tables"):
            new_status = None
        if new_status:
            what = {"biz": "사업의 내용", "note": "재무제표 주석"}[scope]
            note = (f"[machine {mod.TOOL_VERSION}] 원문 {what} 표와 기계 대조 전부 일치 — "
                    f"저장 표 {res.counts.get('db_tables', 0)}"
                    if new_status == "passed" else
                    f"[machine {mod.TOOL_VERSION}] 원문에 {what} 섹션이 없고 저장 표도 없음")
            conn.execute(text("""
                UPDATE verification.scope_progress_filings
                   SET status = :st, verified_load_seq = :s, verified_scopes = NULL,
                       verified_at = now(), verified_by = verification.actor() || :sfx,
                       note = :n, updated_at = now()
                 WHERE scope = :sc AND rcept_no = :r"""),
                {"st": new_status, "s": seq, "n": note, "sc": scope, "r": rcept, "sfx": ":machine"})
            conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                         {"sc": scope, "c": f["corp_code"], "y": f["fiscal_year"],
                          "p": f["fiscal_period"]})
    return res.verdict


def run(scope: str, limit: int | None = None, shard: tuple[int, int] | None = None) -> dict:
    ops._require("verify")
    if scope not in MODULES:
        raise ops.VqError(f"기계 모듈이 있는 scope: {', '.join(MODULES)}")
    with engine.connect() as conn:
        todo = pending_filings(conn, scope, limit, shard)
    tally: dict[str, int] = {}
    for i, rcept in enumerate(todo, 1):
        try:
            v = check_one(rcept, scope)
        except SourceUnavailable as exc:
            print(f"원문 저장소 연결 안 됨 - 기계 대조 중단({i - 1}/{len(todo)}): {exc}", flush=True)
            tally["storage_down"] = 1
            break
        tally[v] = tally.get(v, 0) + 1
        if i % 200 == 0:
            print(f"  [{i}/{len(todo)}] {tally}", flush=True)
    checked = sum(n for v, n in tally.items() if v != "storage_down")
    return {"scope": scope, "tool": MODULES[scope].TOOL_VERSION, "checked": checked, **tally}


def repass(scope: str, limit: int | None = None, shard: tuple[int, int] | None = None,
           log=print) -> dict:
    """Re-compare filings passed/skipped by an OLDER machine version with the current one.

    Clean keeps the pass (only the stored check is replaced, status untouched). Anything else
    demotes the filing to pending and drops the check, so the normal pass handles it (auto issue
    or model review). A skipped filing stays skipped only while it is still no_structure with no
    stored table. Admin only: it reverses passed verdicts (same rule as report's `machine repass`)."""
    if ops.role() != "admin":
        raise ops.VqError("scope repass 는 admin(main) 전용 — passed 판정을 되돌리기 때문")
    mod = MODULES[scope]
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT pf.rcept_no, pf.status, pf.corp_code, pf.fiscal_year, pf.fiscal_period,
                   coalesce(mc.audit, false)
            FROM verification.scope_progress_filings pf
            LEFT JOIN verification.scope_machine_checks mc
                   ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
            WHERE pf.scope = :sc AND pf.status IN ('passed', 'skipped')
              AND (mc.rcept_no IS NULL OR mc.tool_version <> :tv)
            ORDER BY pf.rcept_no"""), {"sc": scope, "tv": mod.TOOL_VERSION}).fetchall()
    if shard:
        rows = [r for r in rows if int(r[0]) % shard[1] == shard[0]]
    total = {"checked": 0, "kept": 0, "demoted": 0, "no_source": 0}
    for rcept, status, corp, fy, fp, was_audit in rows:
        if limit is not None and total["checked"] + total["no_source"] >= limit:
            break
        with engine.connect() as conn:
            path = _source_path(conn, rcept)
            if path is None:
                total["no_source"] += 1
                continue
            res = compare_source(conn, mod, rcept, path)
        total["checked"] += 1
        keep = res.verdict == "clean" or (
            status == "skipped" and res.verdict == "no_structure" and not res.counts.get("db_tables"))
        with ops._Tx(evidence=f"[scope repass {mod.TOOL_VERSION}] {res.verdict}") as conn:
            cur = conn.execute(text("""
                SELECT status FROM verification.scope_progress_filings
                WHERE scope = :sc AND rcept_no = :r FOR UPDATE"""), {"sc": scope, "r": rcept}).scalar()
            if cur != status:
                continue
            seq = conn.execute(text("SELECT verification.ensure_scope_baseline(:r, :sc)"),
                               {"r": rcept, "sc": scope}).scalar()
            if keep:
                _store_check(conn, rcept, scope, seq, mod, res, was_audit)   # keep the audit record
                total["kept"] += 1
                continue
            conn.execute(text("""
                UPDATE verification.scope_progress_filings
                   SET status = 'pending',
                       note = left(coalesce(note || ' / ', '') || :n, 2000), updated_at = now()
                 WHERE scope = :sc AND rcept_no = :r"""),
                {"sc": scope, "r": rcept,
                 "n": f"[scope repass {mod.TOOL_VERSION}] 기계 재대조 {res.verdict} → 재검토"})
            conn.execute(text("DELETE FROM verification.scope_machine_checks WHERE scope = :sc AND rcept_no = :r"),
                         {"sc": scope, "r": rcept})
            conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                         {"sc": scope, "c": corp, "y": fy, "p": fp})
            total["demoted"] += 1
        if total["checked"] % 200 == 0:
            log(json.dumps(total, ensure_ascii=False))
    return total


def audit_draw(scope: str, pct: float | None = None, apply: bool = False) -> dict:
    """Retroactive audit draw over filings the machine already passed (clean, current version).

    check_one draws at pass time, so filings passed before the draw existed never had a chance.
    The draw here is deterministic (hash of the rcept number), so running it again picks the same
    filings and never draws twice. A drawn filing goes back to pending with the audit flag set,
    which is exactly the state check_one leaves a freshly drawn clean filing in."""
    ops._require("verify")
    mod = MODULES[scope]
    with engine.connect() as conn:
        pct = audit_pct(conn) if pct is None else pct
        rows = conn.execute(text("""
            SELECT pf.rcept_no, pf.corp_code, pf.fiscal_year, pf.fiscal_period
            FROM verification.scope_progress_filings pf
            JOIN verification.scope_machine_checks mc ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
            JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
            WHERE pf.scope = :sc AND pf.status = 'passed' AND pf.verified_by LIKE '%\:machine'
              AND mc.verdict = 'clean' AND NOT mc.audit
              AND coalesce(mc.counts->>'db_tables', '1') <> '0'
              AND mc.load_seq = sl.load_seq AND mc.tool_version = :tv
              AND abs(hashtext(pf.rcept_no || '\:audit')) % 10000 < :cut
            ORDER BY pf.rcept_no"""), {"sc": scope, "tv": mod.TOOL_VERSION, "cut": int(pct * 100)}).fetchall()
    out = {"scope": scope, "pct": pct, "drawn": len(rows), "applied": False}
    if not apply:
        return out
    for rcept, corp, fy, fp in rows:
        with ops._Tx(evidence=f"[scope audit-draw {pct}%]") as conn:
            conn.execute(text("""
                UPDATE verification.scope_progress_filings
                   SET status = 'pending', verified_at = NULL, verified_by = NULL,
                       note = left(coalesce(note || ' / ', '') || '[audit 추첨 ' || :p || '%]', 2000),
                       updated_at = now()
                 WHERE scope = :sc AND rcept_no = :r AND status = 'passed'"""),
                {"sc": scope, "r": rcept, "p": str(pct)})
            conn.execute(text("""
                UPDATE verification.scope_machine_checks SET audit = true
                 WHERE scope = :sc AND rcept_no = :r"""), {"sc": scope, "r": rcept})
            conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                         {"sc": scope, "c": corp, "y": fy, "p": fp})
    out["applied"] = True
    return out
