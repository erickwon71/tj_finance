"""R411-b retroactive cleanup (docs/rules/10_layer2_parse.md R411-b).

A. note_lines rows of a prior-period column that the first R411 pass missed ('전전기', '전기누계',
   '전기 반기', '전기순손익' ...). Same function as the loader (`fin2.extract.note_scope`).
   Also deletes the matching note_fx_amounts cells and the note table meta of tables left empty.
B. report_lines of statement 'APPR' with col_index > 0 (prior year of the appropriation statement).

Dry run by default (read only). Resumable and idempotent. Triggers mark touched filings dirty.

Usage:
    .venv/bin/python scripts/cleanup_note_scope_r411b_2026-12-05.py
    .venv/bin/python scripts/cleanup_note_scope_r411b_2026-12-05.py --apply
"""
import argparse
import time
from collections import Counter

from sqlalchemy import text

from collector.db import get_session
from fin2.extract.note_scope import is_prior_period_label

_BATCH = 20000
# Candidate prefilter only (the decision is note_scope's): any label that mentions a prior-period word.
_CAND_SQL = text(r"""
    SELECT id, rcept_no, basis, table_seq, col_index, col_label FROM note_lines
    WHERE col_label ~ '(전\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)'
""")


def part_a(apply):
    with get_session() as s:
        rows = s.execute(_CAND_SQL).fetchall()
    print(f"A. candidates with a prior word: {len(rows):,}", flush=True)
    ids, cols, tabs, labels = [], set(), set(), Counter()
    for r in rows:
        if is_prior_period_label(r.col_label):
            ids.append(r.id)
            cols.add((r.rcept_no, r.basis, r.table_seq, r.col_index))
            tabs.add((r.rcept_no, r.basis, r.table_seq))
            labels[r.col_label] += 1
    print(f"A. rows to delete: {len(ids):,} in {len(tabs):,} tables, {len(labels):,} distinct labels", flush=True)
    for lab, n in labels.most_common(8):
        print(f"     {n:>8,}  {lab[:70]}")
    if not apply or not ids:
        return len(ids)
    t0 = time.time()
    for i in range(0, len(ids), _BATCH):
        with get_session() as s:
            s.execute(text("DELETE FROM note_lines WHERE id = ANY(:ids)"), {"ids": ids[i:i + _BATCH]})
            s.commit()
    print(f"A. note_lines deleted ({time.time() - t0:.0f}s)", flush=True)
    fx = 0
    with get_session() as s:
        for rcept, basis, seq, col in cols:
            fx += s.execute(text(
                "DELETE FROM note_fx_amounts WHERE rcept_no=:r AND basis IS NOT DISTINCT FROM :b "
                "AND table_seq=:s AND col_index=:c"), {"r": rcept, "b": basis, "s": seq, "c": col}).rowcount
        s.commit()
    meta = 0
    with get_session() as s:
        for rcept, basis, seq in tabs:
            meta += s.execute(text(
                "DELETE FROM report_tables rt WHERE rt.rcept_no=:r AND rt.statement='note' "
                "AND rt.basis IS NOT DISTINCT FROM :b AND rt.table_seq=:s AND NOT EXISTS ("
                "SELECT 1 FROM note_lines n WHERE n.rcept_no=rt.rcept_no AND n.basis IS NOT DISTINCT FROM rt.basis "
                "AND n.table_seq=rt.table_seq)"), {"r": rcept, "b": basis, "s": seq}).rowcount
        s.commit()
    print(f"A. fx cells deleted {fx:,}; empty note tables (meta) deleted {meta:,}", flush=True)
    return len(ids)


def part_b(apply):
    with get_session() as s:
        ids = [r[0] for r in s.execute(text(
            "SELECT id FROM report_lines WHERE statement='APPR' AND col_index > 0")).fetchall()]
    print(f"B. APPR prior-period rows: {len(ids):,}", flush=True)
    if not apply:
        return len(ids)
    for i in range(0, len(ids), _BATCH):
        with get_session() as s:
            s.execute(text("DELETE FROM report_lines WHERE id = ANY(:ids)"), {"ids": ids[i:i + _BATCH]})
            s.commit()
    print("B. deleted", flush=True)
    return len(ids)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    a = ap.parse_args()
    na = part_a(a.apply)
    nb = part_b(a.apply)
    print(f"{'APPLIED' if a.apply else 'DRY RUN'}: note_lines {na:,} + APPR report_lines {nb:,}")


if __name__ == "__main__":
    main()
