"""Read-only scan (2026-12-18, R433): list filings whose source XML prints a cell ending in '원/주' (own unit per share).
Usage: python scripts/scan_won_per_share_cells_2026-12-18.py OUT_FILE   (4 worker processes; writes rcept,count per line)"""
import re, sys
sys.path.insert(0, ".")
from multiprocessing import Pool
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps

_CELL = re.compile(r"\d\s*원\s*/\s*주\s*\)?\s*(?:&cr;)?\s*<")
_PAT = "원/주".encode("utf-8")
_PAT_CP = "원/주".encode("cp949")

def work(chunk):
    out = []
    with engine.connect() as c:
        for r in chunk:
            try:
                p = mps._source_path(c, r)
                if not p or not p.endswith(".xml"):
                    continue
                raw = open(p, "rb").read()
                if _PAT not in raw and _PAT_CP not in raw:
                    continue
                try:
                    s = raw.decode("utf-8")
                except UnicodeDecodeError:
                    s = raw.decode("cp949", errors="ignore")
                n = len(_CELL.findall(s))
                if n:
                    out.append((r, n))
            except Exception:
                pass
    return out

if __name__ == "__main__":
    with engine.connect() as c:
        rs = [r for (r,) in c.execute(text("select rcept_no from filings where is_final order by 1"))]
    engine.dispose()
    chunks = [rs[i:i + 500] for i in range(0, len(rs), 500)]
    done = 0
    with Pool(4) as pool, open(sys.argv[1], "w") as f:
        for part in pool.imap_unordered(work, chunks):
            for r, n in sorted(part):
                f.write(f"{r},{n}\n")
            f.flush()
            done += 1
            if done % 20 == 0:
                print(f"chunks {done}/{len(chunks)}", flush=True)
