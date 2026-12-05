"""Reload the notes (note_lines + note table meta + note_fx_amounts) of filings the machine note check flags.

Why: after R411 the daemon compares DB and source again; about 6% of filings show missing cells in current-period
columns because their note rows were loaded by an older parser. A fresh extraction (current parser + R411 scope)
removes those gaps. Body tables (BS/IS/CF/SCE/APPR) are not touched: only `store_note_lines` and
`store_report_tables(scope='note')` run (R219 pair).

Only a filing whose fresh extraction has FEWER findings against the source than the stored rows is reloaded
(measured: a filing the fresh parse cannot read cleanly either gains nothing from a reload - those stay for the
fix queue). The count stored rows have comes from the scan jsonl ('n').

Input: one rcept_no per line (--rcept-file), or the mismatch_*.jsonl files written by the scan (--jsonl GLOB).
Resumable: finished rcept_no are appended to --done-file and skipped on the next run.

Usage:
    .venv/bin/python scripts/reload_note_lines_mismatch_2026-12-05.py --jsonl '/path/mismatch_*.jsonl' --workers 4
"""
import argparse
import glob
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger
from sqlalchemy import text

from collector.db import get_session
import fin2.verification.machine_note as mn
from fin2.extract.report_lines import extract_report_lines, store_note_lines, store_report_tables

_TARGET_SQL = text("""
    SELECT d.file_path, f.corp_code, f.fiscal_year, f.fiscal_period
    FROM download_tasks d JOIN filings f USING (rcept_no)
    WHERE d.rcept_no = :r AND d.file_path LIKE '%.xml' LIMIT 1""")


def _worker(args):
    shard, rcepts, done_path, db_n = args
    n_ok = n_err = n_skip = 0
    t0 = time.time()
    with get_session() as s:
        for i, r in enumerate(rcepts, 1):
            row = s.execute(_TARGET_SQL, {"r": r}).first()
            if not row or not Path(row.file_path).exists():
                n_err += 1
                continue
            try:
                lines = extract_report_lines(
                    row.file_path, rcept_no=r, corp_code=row.corp_code, report_fiscal_year=row.fiscal_year,
                    report_fiscal_period=row.fiscal_period, include_notes=True)
                if not any(l.statement == "note" for l in lines):
                    n_err += 1          # nothing read: keep what is stored
                    continue
                src, found = mn.load_source_tables(row.file_path)
                fresh_n = len(mn.compare(mn.tables_from_rows([l for l in lines if l.statement == "note"]),
                                         src, found).findings)
                if fresh_n >= db_n.get(r, 1):
                    n_skip += 1          # a reload would not improve it
                    with open(done_path, "a") as fh:
                        fh.write(r + "\n")
                    continue
                store_note_lines(s, r, lines)
                store_report_tables(s, r, lines, scope="note")
                s.commit()
            except Exception as exc:  # noqa: BLE001
                s.rollback()
                n_err += 1
                logger.error(f"[w{shard}] {r}: {type(exc).__name__}: {exc}")
                continue
            n_ok += 1
            with open(done_path, "a") as fh:
                fh.write(r + "\n")
            if i % 200 == 0:
                logger.info(f"[w{shard}] {i}/{len(rcepts)} ok {n_ok} err {n_err} {time.time() - t0:.0f}s")
    return n_ok, n_err, n_skip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jsonl")
    ap.add_argument("--rcept-file")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--done-file", default="/private/tmp/claude-501/s/644134394326/scratchpad/reload_done.txt")
    a = ap.parse_args()
    rc, db_n = [], {}
    if a.jsonl:
        for p in sorted(glob.glob(a.jsonl)):
            for line in open(p):
                d = json.loads(line)
                if "n" in d:
                    rc.append(d["rcept"])
                    db_n[d["rcept"]] = d["n"]
    if a.rcept_file:
        rc += [l.strip() for l in open(a.rcept_file) if l.strip()]
    done = set(l.strip() for l in open(a.done_file)) if Path(a.done_file).exists() else set()
    rc = sorted(set(rc) - done)
    if a.limit:
        rc = rc[:a.limit]
    print(f"to reload: {len(rc):,} (already done {len(done):,})", flush=True)
    parts = [(i, rc[i::a.workers], a.done_file, db_n) for i in range(a.workers)]
    with Pool(a.workers) as p:
        res = p.map(_worker, parts)
    print("reloaded", sum(r[0] for r in res), "err", sum(r[1] for r in res), "skipped (fresh parse not better)", sum(r[2] for r in res))


if __name__ == "__main__":
    main()
