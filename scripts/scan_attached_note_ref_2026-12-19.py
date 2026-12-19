"""Read-only step 0 (2026-12-19, docs/plans/attached_report_notes_2026-12-19.md): which filings say that the notes are in an
attached audit/review report. Usage: python scripts/scan_attached_note_ref_2026-12-19.py SHARD_I SHARD_N RCEPT_FILE OUT_CSV
csv: rcept_no,source(xml|viewer|none),n_hits,note_rows_in_db,first_hit_text  (text nodes <= 400 chars only)"""
import csv, re, sys
sys.path.insert(0, ".")
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps

NODE = re.compile(r">([^<>]{12,400})<")
ATT = r"(?:첨부|별첨)"
AUD = r"(?:감사|검토)\s*보고서"
A = re.compile(ATT + r"[^.]{0,60}" + AUD + r"[^.]{0,80}주석|주석[^.]{0,80}" + ATT + r"[^.]{0,60}" + AUD)
B = re.compile(r"참조|동일|참고|확인|포함|기재|갈음|대체")
if __name__ == "__main__":
    i, n, src, out = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
    rs = [l.strip() for l in open(src) if l.strip()][i::n]
    with engine.connect() as c, open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        for r in rs:
            try:
                p = mps._source_path(c, r)
                if not p:
                    w.writerow([r, "none", 0, "", ""]); continue
                raw = open(p, "rb").read()
                try: s = raw.decode("utf-8")
                except UnicodeDecodeError: s = raw.decode("cp949", errors="ignore")
                hits = []
                for m in NODE.finditer(s):
                    t = re.sub(r"\s+", " ", m.group(1).replace("&cr;", " ")).strip()
                    if "주석" in t and A.search(t) and B.search(t):
                        hits.append(t)
                db = c.execute(text("select count(*) from note_lines where rcept_no=:r"), {"r": r}).scalar()
                w.writerow([r, "viewer" if ".viewer." in p else "xml", len(hits), db, hits[0][:200] if hits else ""])
            except Exception as e:
                w.writerow([r, "error", 0, "", str(e)[:80]])
            fh.flush()
