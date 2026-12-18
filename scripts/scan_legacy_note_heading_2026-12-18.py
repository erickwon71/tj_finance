"""Scan (2026-12-18, R432): list filings whose note region is newly found by the legacy heading rule. Usage: .venv/bin/python scripts/scan_legacy_note_heading_2026-12-18.py RCEPT_LO RCEPT_HI OUT_FILE   (e.g. 2014 2015; 4 worker processes, ~8 min for 5,951 filings)"""
import sys
sys.path.insert(0,".")
from multiprocessing import Pool
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from parser.xml import dart_xml_parser as P
def work(chunk):
    out=[]
    with engine.connect() as c:
        for r in chunk:
            try:
                p=mps._source_path(c,r)
                if not p or not p.endswith(".xml"): continue
                raw=open(p,'rb').read()
                if b"&cr;" not in raw: continue
                P._R432_LEGACY_NOTE_HEADING=False; a=any(P._note_section_starts(raw)[1])
                if a: continue
                P._R432_LEGACY_NOTE_HEADING=True; b=any(P._note_section_starts(raw)[1])
                if b: out.append(r)
            except Exception as e: pass
    return out
if __name__=="__main__":
    lo,hi=sys.argv[1],sys.argv[2]
    with engine.connect() as c:
        rs=[r for (r,) in c.execute(text("select rcept_no from filings where is_final and rcept_no>=:a and rcept_no<:b order by 1"),{"a":lo,"b":hi})]
    chunks=[rs[i::4] for i in range(4)]
    engine.dispose()
    with Pool(4) as pool: res=pool.map(work,chunks)
    flat=sorted(x for r in res for x in r)
    open(sys.argv[3],"w").write("\n".join(flat)+"\n")
    print(len(rs),"scanned",len(flat),"affected")
