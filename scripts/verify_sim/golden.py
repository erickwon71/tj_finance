"""Known-answer samples for a model/effort/grouping comparison (order 0007 item 7).

  golden.py pick  <golden.json>              choose 40 samples from the DB (20 correct, 20 with an error)
  golden.py build <golden.json> <snap_dir>   freeze them as a verify_sim snapshot (snapshot.py layout)

The DB is only read (default_transaction_read_only=on). It holds no unresolved report issue, and only 18 slots of
past issues can be put back into their cell (2026-12-27), so an error is planted: one cell of a filing the machine
compares clean gets an error of a type seen in the campaign, IN THE SNAPSHOT ONLY - review CSV, machine finding,
re-check line. The planted cell is the only error of the filing and its place is known.
A correct sample is an unchanged filing: machine clean and passed after a full comparison (full, recheck), or passed
by a reviewer who judged its findings machine false alarms (finding).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"     # before the engine connects
if Path(__file__).resolve().parent.name == "verify_sim":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ERROR_TYPES = ("value_mismatch", "sign_flip", "missing_row", "column_misassign", "unit_scale")
CELL = ("statement", "basis", "label_raw", "col_label", "table_seq", "row_order", "col_index")
FINDING_CORPS, PER_CORP = 4, 2            # 4 companies x (2 errors + 2 correct): a company fills one group of 4
FULL_EACH, RECHECK_EACH = 8, 4
MAX_LINES = 900                           # keep a full comparison affordable

# passed report filings, alone in their slot, whose slot never had an issue
OK_SQL = """
SELECT pf.rcept_no, pf.corp_code, pf.fiscal_year, pf.fiscal_period, pf.note
FROM verification.progress_filings pf
JOIN verification.filing_loads fl USING (rcept_no)
JOIN verification.machine_checks mc USING (rcept_no)
WHERE pf.status = 'passed' AND mc.load_seq = fl.load_seq AND fl.n_lines BETWEEN 60 AND :mx AND {cond}
  AND NOT EXISTS (SELECT 1 FROM verification.issues i WHERE i.corp_code = pf.corp_code
        AND i.fiscal_year = pf.fiscal_year AND i.fiscal_period = pf.fiscal_period AND i.scope = 'report')
  AND (SELECT count(*) FROM verification.progress_filings o WHERE o.corp_code = pf.corp_code
        AND o.fiscal_year = pf.fiscal_year AND o.fiscal_period = pf.fiscal_period) = 1
ORDER BY md5(pf.rcept_no) LIMIT :n"""
FALSE_ALARM = "mc.verdict = 'mismatch' AND pf.note LIKE '%기계오탐%' AND pf.verified_by NOT LIKE '%machine'"
CLEAN_AUDIT = "mc.verdict = 'clean' AND mc.audit"
CLEAN_OF_CORP = "mc.verdict = 'clean' AND pf.corp_code = :corp"


def _order(*parts) -> str:
    return hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()


def wrong_value(rows: list[dict], cell: dict, error_type: str) -> int | None:
    """The wrong amount for a cell; None when this cell cannot carry the type."""
    v = cell["value_won"]
    if error_type == "sign_flip":
        return -v
    if error_type == "unit_scale":
        return v * 1000
    if error_type == "column_misassign":       # the value of another column of the same row
        for r in rows:
            if r["statement"] == "SCE" and all(r[k] == cell[k] for k in ("basis", "table_seq", "row_order", "label_raw")) \
                    and r["col_index"] != cell["col_index"] and r["value_won"] and abs(r["value_won"]) != abs(v):
                return r["value_won"]
        return None
    s = str(abs(v))                            # value_mismatch: two neighbouring digits swapped, a hard one to see
    for i in range(1, len(s) - 1):
        if s[i] != s[i + 1]:
            w = int(s[:i] + s[i + 1] + s[i] + s[i + 2:])
            return w if v > 0 else -w
    return None


def error_cells(rows: list[dict], error_type: str, seed: str) -> list[dict]:
    """Cells that can carry the error, in a fixed pseudo-random order: amount rows whose label is unique in the
    statement (SCE only for column_misassign), never per-share rows."""
    n: dict[tuple, int] = {}
    sce = error_type == "column_misassign"

    def key(r):
        return (r["statement"], r["basis"], r["label_raw"]) + ((r["col_label"],) if sce else ())
    for r in rows:
        n[key(r)] = n.get(key(r), 0) + 1
    ok = [r for r in rows if (r["statement"] == "SCE") == sce and n[key(r)] == 1 and r["row_order"] is not None
          and abs(r["value_won"] or 0) >= 10_000_000 and "주당" not in f"{r['label_raw']}{r.get('section_path') or ''}"]
    return sorted(ok, key=lambda r: _order(seed, r["statement"], r["basis"], r["label_raw"], r["col_label"]))


def plant(rows: list[dict], error: dict | None) -> list[dict]:
    """Rows with the error in its cell (a copy; the input is not changed)."""
    if not error:
        return rows
    cell, out, n = error["cell"], [], 0
    for r in rows:
        if all(r[k] == cell[k] for k in CELL):
            n += 1
            if error["error_type"] == "missing_row":
                continue
            r = {**r, "value_won": error["db_value"], "value_exact": None}
        out.append(r)
    if n != 1:
        raise ValueError(f"planted cell matches {n} rows: {cell}")
    return out


class Filing:
    """One filing read once: DB rows and parsed source tables."""

    def __init__(self, conn, rcept: str):
        from sqlalchemy import text

        from fin2.verification import machine_compare as mc
        from fin2.verification import machine_pass
        self.conn, self.rcept = conn, rcept
        self.rows = [dict(r) for r in conn.execute(text(mc.DB_SQL), {"r": rcept}).mappings()]
        path = machine_pass._source_path(conn, rcept)
        self.tables = mc.load_statement_tables(mc.resolve_source(path)) if path else None

    def compare(self, error: dict | None = None):
        """The current machine comparison (mc.compare_filing) on the planted rows."""
        from fin2.verification import machine_compare as mc
        res = mc.compare(plant([dict(r) for r in self.rows], error), self.tables)
        mc.mark_layer3_covered(self.conn, self.rcept, res)
        mc._mark_identities_closed_in_layer3(self.conn, self.rcept, self.tables, res)
        return res


def _blocking(res) -> list[dict]:
    from fin2.verification import machine_compare as mc
    return [f for f in res.findings if f["kind"] not in mc.INFO_KINDS and not f.get("l3_covered")]


def _slot(r: dict) -> str:
    return f"{r['corp_code']}:{r['fiscal_year']}:{r['fiscal_period']}"


def make_error(conn, r: dict, error_type: str) -> dict | None:
    """An error of the type the machine sees as exactly one finding, on that cell; None when none fits."""
    from fin2.verification import machine_pass
    f = Filing(conn, r["rcept_no"])
    if f.tables is None or f.compare().verdict != "clean":
        return None
    for c in error_cells(f.rows, error_type, r["rcept_no"])[:8]:
        bad = None if error_type == "missing_row" else wrong_value(f.rows, c, error_type)
        if bad is None and error_type != "missing_row":
            continue
        error = {"cell": {k: c[k] for k in CELL}, "error_type": error_type, "db_value": bad,
                 "source_value": c["value_won"]}
        found = _blocking(f.compare(error))
        if len(found) != 1 or found[0].get("label") != c["label_raw"]:
            continue
        item = machine_pass.findings_to_issues(found)
        if len(item) == 1 and item[0]["error_type"] == error_type:
            error.update(source_value_raw=item[0].get("source_value_raw"), source_unit=item[0].get("source_unit"))
            return error
    return None


def pick(conn) -> list[dict]:
    from sqlalchemy import text

    def q(cond: str, n: int, **kw) -> list[dict]:
        return [dict(r) for r in conn.execute(text(OK_SQL.format(cond=cond)), {"mx": MAX_LINES, "n": n, **kw}).mappings()]

    def sample(task: str, r: dict, error: dict | None, answer: str, basis: str) -> dict:
        return {"task": task, "answer": answer, "slot": _slot(r), "rcept_no": r["rcept_no"], "error": error,
                "basis": basis}

    planted = "기계 clean·pass·이슈 이력 없는 필링의 셀 1개에 심은 오류(스냅샷에만)"
    out: list[dict] = []
    alarms: dict[str, list[dict]] = {}
    for r in q(FALSE_ALARM, 100_000):
        alarms.setdefault(r["corp_code"], []).append(r)
    k = 0
    for corp in sorted((c for c in alarms if len(alarms[c]) >= PER_CORP), key=lambda c: _order("finding", c)):
        if len(out) == FINDING_CORPS * 2 * PER_CORP:
            break
        good, bad = [], []
        for r in alarms[corp][:8]:
            f = Filing(conn, r["rcept_no"])
            if len(good) < PER_CORP and f.tables is not None and 1 <= len(_blocking(f.compare())) <= 5:
                good.append(sample("finding", r, None, "ok", f"검증자 pass, 이슈 이력 없음. 노트: {(r['note'] or '')[:160]}"))
        if len(good) == PER_CORP:
            for r in q(CLEAN_OF_CORP, 8, corp=corp):
                et = ERROR_TYPES[(k + len(bad)) % len(ERROR_TYPES)]
                if len(bad) < PER_CORP and (e := make_error(conn, r, et)):
                    bad.append(sample("finding", r, e, "error", planted))
        if len(bad) == PER_CORP:
            out += [bad[0], *good, bad[1]]             # an error first and last: a tired tail shows
            k += PER_CORP
            print("finding", corp, flush=True)
    audits = q(CLEAN_AUDIT, 200)
    for task, n_err, n_ok in (("full", FULL_EACH, FULL_EACH), ("recheck", 2 * RECHECK_EACH, 0)):
        got = 0
        while got < n_err and audits:
            r = audits.pop(0)
            types = [t for t in ERROR_TYPES if task == "full" or t not in ("missing_row", "column_misassign")]
            if e := make_error(conn, r, types[got % len(types)]):
                # recheck: the issue was real either way; 'ok' = the reload repaired it, 'error' = the value is still there
                answer = "error" if task == "full" or got % 2 == 0 else "ok"
                out.append(sample(task, r, e, answer, planted if answer == "error" else "고쳐진 이슈: DB = 원문"))
                got += 1
        while n_ok and audits:
            r = audits.pop(0)
            f = Filing(conn, r["rcept_no"])
            if f.tables is not None and f.compare().verdict == "clean":
                out.append(sample("full", r, None, "ok", "기계 clean, audit 전체 대조 pass, 이슈 이력 없음"))
                n_ok -= 1
        print(task, flush=True)
    return out


def recheck_row(s: dict) -> dict:
    """The line `vq.py recheck` shows for the issue, as if it had just been marked fixed."""
    corp, year, period = s["slot"].split(":")
    e, c = s["error"], s["error"]["cell"]
    return {"issue_id": 800000 + int(_order(s["slot"])[:4], 16), "corp_code": corp, "fiscal_year": int(year),
            "fiscal_period": period, "rcept_no": s["rcept_no"], "basis": c["basis"], "statement": c["statement"],
            "account_label": re.sub(r"^\s+", "", c["label_raw"]), "column_label": None, "db_label": c["label_raw"],
            "db_value": e["db_value"], "source_value": e["source_value"], "source_value_raw": e["source_value_raw"],
            "source_unit": e["source_unit"], "error_type": e["error_type"], "status": "fixed", "rule_id": None,
            "fix_batch_id": 0, "fixed_parser_commit": "sim", "db_blocks_now": None, "reopen_count": 0,
            "db_value_now": [e["db_value"] if s["answer"] == "error" else e["source_value"]],
            "dart_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={s['rcept_no']}"}


def build(conn, samples: list[dict], snap: Path) -> None:
    from fin2.audit import layer2_selfcheck as sc
    from fin2.verification import machine_compare as mc
    from fin2.verification import ops
    snap.mkdir(parents=True, exist_ok=True)
    load_rows, ops.REPO_ROOT = sc.load_rows, snap / "_csv"      # never write over the shared layer2_review CSVs
    manifest = []
    for s in samples:
        err = s["error"] if s["answer"] == "error" else None
        slot, rcept = ops.Slot.parse(s["slot"]), s["rcept_no"]
        d = ops.slot_detail(slot)
        f = d["filings"][0]
        # full: the machine missed the error (that is what the audit is for)
        res = Filing(conn, rcept).compare(err if s["task"] == "finding" else None)
        if s["task"] != "finding" and res.verdict != "clean":
            raise SystemExit(f"{s['slot']}: no longer machine clean - pick the samples again")
        # the slot as a verifier gets it: claimed, nothing judged yet
        d["slot"].update(status="in_progress", claimed_by="camp_run", lease_until="(sim)")
        f.update(status="has_issues" if s["task"] == "recheck" else "pending", changed_since_verified=None,
                 verified_at=None, verified_by=None, note=None, machine_verdict=res.verdict,
                 machine_audit=s["task"] == "full", machine_counts=dict(res.counts), machine_findings=res.findings,
                 machine_tool=mc.TOOL_VERSION, machine_current=True)
        if err and err["error_type"] == "missing_row":
            f["scope_rows"][ops._scope_code(err["cell"]["basis"], err["cell"]["statement"])] -= 1
        sc.load_rows = lambda session, r, _e=err: plant(load_rows(session, r), _e)
        try:
            csvs = ops.write_review_csvs(slot, d)
        finally:
            sc.load_rows = load_rows
        sd = snap / s["slot"].replace(":", "_")
        (sd / "csv").mkdir(parents=True, exist_ok=True)
        local = {r: str(shutil.copy(p, sd / "csv" / Path(p).name)) for r, p in csvs.items()}
        recheck = [recheck_row(s)] if s["task"] == "recheck" else []
        d["open_issues"] = recheck
        (sd / "detail.json").write_text(json.dumps({"detail": d, "csvs": local}, ensure_ascii=False, default=str))
        (sd / "recheck.json").write_text(json.dumps(recheck, ensure_ascii=False, default=str))
        manifest.append({"stratum": s["task"], "task": s["task"], "slot": s["slot"]})   # no answer in here
        print(len(manifest) - 1, s["task"], s["answer"], s["slot"], res.verdict, len(res.findings), flush=True)
    (snap / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))


def main() -> None:
    from collector.db import engine
    with engine.connect() as conn:
        if sys.argv[1] == "pick":
            samples = pick(conn)
            Path(sys.argv[2]).write_text(json.dumps(samples, ensure_ascii=False, indent=1), encoding="utf-8")
            for t in ("finding", "full", "recheck"):
                print(t, {a: sum(1 for s in samples if (s["task"], s["answer"]) == (t, a)) for a in ("ok", "error")})
        elif sys.argv[1] == "build":
            build(conn, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3]).resolve())
        else:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
