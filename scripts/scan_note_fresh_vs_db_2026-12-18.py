"""Read-only scan (2026-12-18): for every filing in RCEPT_FILE compare the machine_note findings of the STORED note rows with those of a fresh extraction (current parser). Writes CSV rcept,db_findings,fresh_findings; filings with fresh < db are worth a reload (batch add-targets + batch reload).

Usage: .venv/bin/python scripts/scan_note_fresh_vs_db_2026-12-18.py RCEPT_FILE OUT_CSV   (4 worker processes, ~40 min for 4,000 filings)
"""
import sys, os
from multiprocessing import Pool
sys.path.insert(0, ".")
from pathlib import Path
from collector.db import get_session, engine
import fin2.verification.machine_note as mn
from fin2.verification import machine_pass_scope as mps
from fin2.extract.report_lines import extract_report_lines
from fin2.verification.ops import _sd_path
from sqlalchemy import text
from loguru import logger
logger.remove()
def work(args):
    k, rc = args
    out = []
    with engine.connect() as c:
        for r in rc:
            try:
                path = mps._source_path(c, r)
                if not path: continue
                row = c.execute(text("select corp_code, fiscal_year, fiscal_period from filings where rcept_no=:r"), {"r": r}).first()
                src, found = mn.load_source_tables(path)
                db_n = len(mn.compare(mn.load_db_tables(c, r), src, found).findings)
                lines = extract_report_lines(path, rcept_no=r, corp_code=row.corp_code, report_fiscal_year=row.fiscal_year,
                                             report_fiscal_period=row.fiscal_period, include_notes=True)
                notes = [l for l in lines if l.statement == "note"]
                if not notes: continue
                fr_n = len(mn.compare(mn.tables_from_rows(notes), src, found).findings)
                out.append((r, db_n, fr_n))
            except Exception as e:
                out.append((r, -1, -1))
    return out
if __name__ == "__main__":
    rc = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    with Pool(4) as p:
        res = p.map(work, [(i, rc[i::4]) for i in range(4)])
    with open(sys.argv[2], "w") as f:
        for part in res:
            for r, a, b in part: f.write(f"{r},{a},{b}\n")
