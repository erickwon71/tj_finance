"""Read-only (2026-12-19): short lines containing '주석' in filings that still have 0 note rows, grouped by normalized form.
Usage: python scripts/scan_marker_candidates_2026-12-19.py RCEPT_FILE OUT_PREFIX
Writes OUT_PREFIX_forms.csv (form,filings,example_rcept,is_marker_now,kind_now) and OUT_PREFIX_filings.csv (rcept,viewer,n_candidate_lines,top_form)."""
import re, sys, csv, collections
sys.path.insert(0, ".")
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from fin2.extract import legacy_notes as ln

SENT = re.compile(r"참조|참고|다음과|같이|있습니다|입니다|합니다|됩니다|주석\s*\d|\(주석|주석\s*[0-9]|주석을|주석은|주석에서|주석의\s*\d|첨부")
TXT = re.compile(r">([^<>]{2,80})<")
if __name__ == "__main__":
    rs = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    forms = collections.defaultdict(set); ex = {}; sample = {}
    per = {}
    with engine.connect() as c:
        for r in rs:
            p = mps._source_path(c, r)
            raw = open(p, "rb").read()
            try: s = raw.decode("utf-8")
            except UnicodeDecodeError: s = raw.decode("cp949", errors="ignore")
            hits = []
            for m in TXT.finditer(s):
                t = re.sub(r"\s+", " ", m.group(1).replace("&cr;", " ")).strip()
                if "주석" not in t or len(t) > 45 or SENT.search(t):
                    continue
                if not re.search(r"재무제표|^\W*\d*\W*주석\W*$|연결|별도|개별", t):
                    continue
                hits.append(t)
            per[r] = (".viewer." in p, hits)
            for t in set(hits):
                f = re.sub(r"\d+", "N", t)
                forms[f].add(r); ex.setdefault(f, (r, t))
    with open(sys.argv[2] + "_forms.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["form", "filings", "example_rcept", "example_text", "is_marker_now", "kind_now"])
        for f, rr in sorted(forms.items(), key=lambda kv: -len(kv[1])):
            r0, t0 = ex[f]
            w.writerow([f, len(rr), r0, t0, int(ln._is_note_marker(t0)), ln._marker_kind(t0) if ln._is_note_marker(t0) else ""])
    with open(sys.argv[2] + "_filings.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["rcept_no", "viewer", "n_lines", "n_forms_not_marker"])
        for r, (v, h) in per.items():
            nm = len({x for x in h if not ln._is_note_marker(x)})
            w.writerow([r, int(v), len(h), nm])
