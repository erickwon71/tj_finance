"""Read-only (2026-12-19): per filing, note rows fresh with R434-b ON vs OFF (+ rows in DB). Usage: python scripts/scan_r434b_marker_effect_2026-12-19.py SHARD_I SHARD_N RCEPT_FILE OUT_CSV  (csv: rcept,db,off,on)"""
import sys
sys.path.insert(0, ".")
from loguru import logger; logger.remove()
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from fin2.extract import legacy_notes as ln
from fin2.extract.report_lines import extract_report_lines

i, n, src, out = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
rc = [l.strip() for l in open(src) if l.strip()][i::n]
with engine.connect() as c, open(out, "w") as f:
    for r in rc:
        try:
            p = mps._source_path(c, r)
            row = c.execute(text("select corp_code,fiscal_year,fiscal_period from filings where rcept_no=:r"), {"r": r}).first()
            res = []
            for flag in (False, True):
                ln._R434B_SYMBOL_MARKER = flag
                L = extract_report_lines(p, rcept_no=r, corp_code=row[0], report_fiscal_year=row[1], report_fiscal_period=row[2], include_notes=True)
                res.append(sum(1 for l in L if l.statement == "note"))
            db = c.execute(text("select count(*) from note_lines where rcept_no=:r"), {"r": r}).scalar()
            f.write(f"{r},{db},{res[0]},{res[1]}\n")
        except Exception:
            f.write(f"{r},-1,-1,-1\n")
        f.flush()
