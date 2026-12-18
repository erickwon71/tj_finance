"""Recheck (2026-12-18): re-run the CURRENT machine_note on the filings of the open / reopened / fixing note issues of one error_type and split the issue ids into gone (no longer reported -> no_fix batch) and still (still reported). Optional env IDS=<file of comma separated issue ids> limits the issues.

Usage: .venv/bin/python scripts/recheck_note_issues_2026-12-18.py OUT_DIR ERROR_TYPE   (writes OUT_DIR/gone_<type>.txt and still_<type>.txt; OUT_DIR must exist)
"""
import os, sys, random, collections
sys.path.insert(0, ".")
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps, scope_issues as si
from fin2.verification.scope_issues import findings_to_items
mod = mps.MODULES["note"]
with engine.connect() as c:
    rows = [dict(r) for r in c.execute(text("""SELECT issue_id, rcept_no, basis, table_ref, column_label, db_label, source_value_raw
      FROM verification.issues WHERE scope='note' AND error_type=:et AND status IN ('open','reopened','fixing','reopened')"""), {"et": sys.argv[2]})
      .mappings()]
IDS=set(open(os.environ['IDS']).read().split(',')) if os.environ.get('IDS') else None
if IDS: rows=[r for r in rows if str(r['issue_id']) in IDS]
by = collections.defaultdict(list)
for r in rows: by[r["rcept_no"]].append(r)
rc = sorted(by); random.seed(1); sample = rc
still_n = gone_n = 0; ex = []; gone = []
for rcept in sample:
    with engine.connect() as c:
        path = mps._source_path(c, rcept)
        res = mod.compare_filing(c, rcept, path) if path else None
    if res is None: continue
    now = {(i.get("basis"), i["table_ref"], i.get("column_label"), i.get("db_label"), i.get("source_value_raw"))
           for i in findings_to_items("note", res.findings, "x")}
    for i in by[rcept]:
        k = (i["basis"], i["table_ref"], i["column_label"], i["db_label"], i["source_value_raw"])
        if k in now: still_n += 1; ex.append(i["issue_id"])
        else: gone_n += 1; gone.append(i["issue_id"])
print("filings", len(sample), "still", still_n, "gone", gone_n, "ex", ex[:5])

open(sys.argv[1]+"/gone_"+sys.argv[2]+".txt","w").write(",".join(map(str,gone)))
open(sys.argv[1]+"/still_"+sys.argv[2]+".txt","w").write(",".join(map(str,ex)))
