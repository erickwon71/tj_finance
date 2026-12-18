"""Run the CURRENT machine_note on stored rows of given filings and print findings. Usage: .venv/bin/python scripts/machine_note_one_filing_2026-12-18.py RCEPT [RCEPT ...]"""
import sys
sys.path.insert(0,".")
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
mod=mps.MODULES["note"]
for r in sys.argv[1:]:
    with engine.connect() as c:
        p=mps._source_path(c,r); res=mod.compare_filing(c,r,p)
    print(r,p,len(res.findings))
    for f in res.findings[:5]: print("  ",f)
