"""R411 retroactive cleanup: remove prior-period note columns and accounting-policy notes already loaded.

Same rule as the loader (`fin2/extract/note_scope.py`) - this script imports its functions, so the
DB ends up exactly as a fresh load would leave it (docs/rules/10_layer2_parse.md R411).

Per corp (one transaction each, resumable: a second run finds nothing left to delete):
  note_lines        rows of a prior-period column, rows of an accounting-policy table
  note_fx_amounts   cells of those prior-period columns / policy tables
  report_tables     note table meta of a policy table, and of a table whose rows are all gone

Default is a DRY RUN (read only). Nothing is deleted without --apply.
The statement-level trigger `vnl_mark_del` marks every touched filing dirty, so the verification
note scope re-checks it by itself.

Disk space is NOT returned by DELETE; rewrite the table afterwards (scripts/vacuum_db.py or VACUUM FULL).

Usage:
    .venv/bin/python scripts/cleanup_note_scope_r411_2026-12-04.py --sample-corps 40
    .venv/bin/python scripts/cleanup_note_scope_r411_2026-12-04.py                       # full dry run
    .venv/bin/python scripts/cleanup_note_scope_r411_2026-12-04.py --apply --max-corps 200
    .venv/bin/python scripts/cleanup_note_scope_r411_2026-12-04.py --apply
"""
import argparse
import random
import time
from types import SimpleNamespace

from sqlalchemy import text

from collector.db import get_session
from fin2.extract.note_scope import is_accounting_policy_title, is_prior_period_label

_ROWS_SQL = text("""
    SELECT n.id, n.rcept_no, n.basis, n.table_seq, n.col_index, n.col_label, rt.section_path
    FROM note_lines n
    LEFT JOIN report_tables rt
           ON rt.rcept_no = n.rcept_no AND rt.statement = 'note'
          AND rt.basis IS NOT DISTINCT FROM n.basis AND rt.table_seq = n.table_seq
    WHERE n.corp_code = :c
""")
_BATCH = 20000


def classify(rows):
    """-> (ids to delete, prior cols, policy tables, kept-count per table, dropped-count per table)."""
    drop_ids, prior_cols, policy_tabs = [], set(), set()
    kept, dropped = {}, {}
    n_prior = n_policy = 0
    for r in rows:
        tab = (r.rcept_no, r.basis, r.table_seq)
        if is_accounting_policy_title(r.section_path):
            policy_tabs.add(tab)
            drop_ids.append(r.id)
            dropped[tab] = dropped.get(tab, 0) + 1
            n_policy += 1
        elif is_prior_period_label(r.col_label):
            prior_cols.add(tab + (r.col_index,))
            drop_ids.append(r.id)
            dropped[tab] = dropped.get(tab, 0) + 1
            n_prior += 1
        else:
            kept[tab] = kept.get(tab, 0) + 1
    return drop_ids, prior_cols, policy_tabs, kept, dropped, n_prior, n_policy


def process_corp(session, corp, apply):
    rows = session.execute(_ROWS_SQL, {"c": corp}).fetchall()
    total = len(rows)
    drop_ids, prior_cols, policy_tabs, kept, dropped, n_prior, n_policy = classify(rows)
    out = {"total": total, "prior": n_prior, "policy": n_policy, "fx": 0, "tables": 0}
    # tables left with no row at all (their meta goes too)
    empty_tabs = {t for t in dropped if t not in kept}
    if not apply or not drop_ids:
        return out
    for i in range(0, len(drop_ids), _BATCH):
        session.execute(text("DELETE FROM note_lines WHERE id = ANY(:ids)"), {"ids": drop_ids[i:i + _BATCH]})
    for rcept, basis, seq, col in prior_cols:
        out["fx"] += session.execute(text(
            "DELETE FROM note_fx_amounts WHERE rcept_no=:r AND basis IS NOT DISTINCT FROM :b "
            "AND table_seq=:s AND col_index=:c"), {"r": rcept, "b": basis, "s": seq, "c": col}).rowcount
    for rcept, basis, seq in policy_tabs:
        out["fx"] += session.execute(text(
            "DELETE FROM note_fx_amounts WHERE rcept_no=:r AND basis IS NOT DISTINCT FROM :b AND table_seq=:s"),
            {"r": rcept, "b": basis, "s": seq}).rowcount
    for rcept, basis, seq in policy_tabs | empty_tabs:
        out["tables"] += session.execute(text(
            "DELETE FROM report_tables WHERE rcept_no=:r AND statement='note' "
            "AND basis IS NOT DISTINCT FROM :b AND table_seq=:s"), {"r": rcept, "b": basis, "s": seq}).rowcount
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    ap.add_argument("--sample-corps", type=int, help="dry run on N random corps and extrapolate")
    ap.add_argument("--max-corps", type=int, help="stop after N corps with something to delete")
    ap.add_argument("--until-corp", help="only corps with corp_code <= this (to re-clean what an earlier run covered)")
    ap.add_argument("--sleep", type=float, default=0.0, help="seconds between corps")
    a = ap.parse_args()
    if a.apply and a.sample_corps:
        ap.error("--sample-corps is a dry-run option")

    with get_session() as s:
        corps = [r[0] for r in s.execute(text("SELECT DISTINCT corp_code FROM filings ORDER BY 1")).fetchall()]
    if a.until_corp:
        corps = [c for c in corps if c <= a.until_corp]
    n_all = len(corps)
    if a.sample_corps:
        random.seed(1)
        corps = random.sample(corps, min(a.sample_corps, n_all))
    tot = {"total": 0, "prior": 0, "policy": 0, "fx": 0, "tables": 0}
    t0 = time.time()
    touched = 0
    for i, c in enumerate(corps, 1):
        with get_session() as s:
            r = process_corp(s, c, a.apply)
            if a.apply:
                s.commit()
        for k in tot:
            tot[k] += r[k]
        if r["prior"] or r["policy"]:
            touched += 1
        if i % 25 == 0 or i == len(corps):
            print(f"[{i}/{len(corps)}] {time.time() - t0:.0f}s rows={tot['total']:,} prior={tot['prior']:,} "
                  f"policy={tot['policy']:,} fx={tot['fx']:,} tables={tot['tables']:,}", flush=True)
        if a.max_corps and a.apply and touched >= a.max_corps:
            print("stopped at --max-corps")
            break
        if a.sleep:
            time.sleep(a.sleep)
    gone = tot["prior"] + tot["policy"]
    share = gone / tot["total"] if tot["total"] else 0
    print(f"{'APPLIED' if a.apply else 'DRY RUN'}: {gone:,} of {tot['total']:,} note rows ({100 * share:.1f}%) "
          f"= prior {tot['prior']:,} + policy {tot['policy']:,}")
    if a.sample_corps and not a.apply:
        print(f"sample of {len(corps)}/{n_all} corps -> rows share applies to the 268M-row table "
              f"(~{share * 268_000_000:,.0f} rows) - corp size varies, treat as an estimate")


if __name__ == "__main__":
    main()
