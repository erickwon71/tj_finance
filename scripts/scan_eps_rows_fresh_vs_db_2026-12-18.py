"""Read-only scan (2026-12-18, R433): for every filing in RCEPT_FILE count note rows whose label contains '주당' in the STORED note_lines and in a fresh extraction (current parser). Writes CSV rcept,db_rows,fresh_rows; fresh > db means the reload adds EPS rows.
Usage: .venv/bin/python scripts/scan_eps_rows_fresh_vs_db_2026-12-18.py RCEPT_FILE OUT_CSV   (4 worker processes)"""
import sys
sys.path.insert(0, ".")
from multiprocessing import Pool
from sqlalchemy import text
from loguru import logger
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from fin2.extract.report_lines import extract_report_lines
logger.remove()

def work(rc):
    out = []
    with engine.connect() as c:
        for r in rc:
            try:
                path = mps._source_path(c, r)
                if not path:
                    continue
                row = c.execute(text("select corp_code, fiscal_year, fiscal_period from filings where rcept_no=:r"), {"r": r}).first()
                db_n = c.execute(text("select count(*) from note_lines where rcept_no=:r and label_raw like '%주당%'"), {"r": r}).scalar()
                lines = extract_report_lines(path, rcept_no=r, corp_code=row.corp_code, report_fiscal_year=row.fiscal_year,
                                             report_fiscal_period=row.fiscal_period, include_notes=True)
                fr_n = sum(1 for l in lines if l.statement == "note" and "주당" in (l.label_raw or ""))
                out.append((r, db_n, fr_n))
            except Exception:
                out.append((r, -1, -1))
    return out

if __name__ == "__main__":
    rc = [l.split(",")[0] for l in open(sys.argv[1]) if l.strip()]
    engine.dispose()
    chunks = [rc[i:i + 100] for i in range(0, len(rc), 100)]
    with Pool(4) as p, open(sys.argv[2], "w") as f:
        for part in p.imap_unordered(work, chunks):
            for r, a, b in part:
                f.write(f"{r},{a},{b}\n")
            f.flush()
