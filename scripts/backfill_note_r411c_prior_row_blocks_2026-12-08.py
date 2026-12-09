"""R411-c backfill: reload the notes (note_lines + note table meta + note_fx_amounts) of filings that still hold
rows under a prior-period ROW marker ('전기말', '전분기' ...).

Only `store_note_lines` and `store_report_tables(scope='note')` run (R219 pair); body tables are not touched.
A filing whose fresh extraction has no note rows is left as is (nothing deleted). Resumable through --done-file.

Usage:
    .venv/bin/python scripts/backfill_note_r411c_prior_row_blocks_2026-12-08.py --rcept-file FILE --done-file DONE --workers 4
"""
import argparse
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger
from sqlalchemy import text

from collector.db import get_session
from fin2.extract.report_lines import extract_report_lines, store_note_lines, store_report_tables
from fin2.verification.ops import _sd_path

REASON = "R411-c backfill: prior-period row blocks are not loaded"
_SRC = text("""
    SELECT CASE WHEN dt.status = 'completed' AND dt.file_type = 'xml' THEN dt.file_path
                WHEN dt.viewer_xml_path IS NOT NULL THEN dt.viewer_xml_path END AS file_path,
           f.corp_code, f.fiscal_year, f.fiscal_period
    FROM download_tasks dt JOIN filings f USING (rcept_no)
    WHERE dt.rcept_no = :r
      AND ((dt.status = 'completed' AND dt.file_type = 'xml' AND dt.file_path IS NOT NULL)
           OR dt.viewer_xml_path IS NOT NULL)
    ORDER BY dt.id DESC LIMIT 1""")


def _worker(args):
    shard, rcepts, done_path = args
    ok = err = skip = 0
    t0 = time.time()
    with get_session() as s:
        for i, r in enumerate(rcepts, 1):
            try:
                row = s.execute(_SRC, {"r": r}).first()
                path = _sd_path(row.file_path) if row and row.file_path else None
                if not path or not Path(path).exists():
                    err += 1
                    continue
                lines = extract_report_lines(
                    path, rcept_no=r, corp_code=row.corp_code, report_fiscal_year=row.fiscal_year,
                    report_fiscal_period=row.fiscal_period, include_notes=True)
                if not any(l.statement == "note" for l in lines):
                    skip += 1                      # nothing read: keep what is stored
                    continue
                s.execute(text("SELECT set_config('verification.load_reason', :x, true)"), {"x": REASON})
                store_note_lines(s, r, lines)
                store_report_tables(s, r, lines, scope="note")
                s.commit()
            except Exception as exc:  # noqa: BLE001
                s.rollback()
                err += 1
                logger.error(f"[w{shard}] {r}: {type(exc).__name__}: {exc}")
                continue
            ok += 1
            with open(done_path, "a") as fh:
                fh.write(r + "\n")
            if i % 200 == 0:
                logger.info(f"[w{shard}] {i}/{len(rcepts)} ok {ok} err {err} skip {skip} {time.time() - t0:.0f}s")
    return ok, err, skip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rcept-file", required=True)
    ap.add_argument("--done-file", required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    rc = [l.strip() for l in open(a.rcept_file) if l.strip()]
    done = set(l.strip() for l in open(a.done_file)) if Path(a.done_file).exists() else set()
    rc = sorted(set(rc) - done)
    if a.limit:
        rc = rc[:a.limit]
    print(f"to reload: {len(rc):,} (already done {len(done):,})", flush=True)
    with Pool(a.workers) as p:
        res = p.map(_worker, [(i, rc[i::a.workers], a.done_file) for i in range(a.workers)])
    print("reloaded", sum(r[0] for r in res), "err", sum(r[1] for r in res), "skip", sum(r[2] for r in res))


if __name__ == "__main__":
    main()
