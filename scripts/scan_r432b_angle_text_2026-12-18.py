"""Read-only scan (2026-12-18, R432-b): list 2014+ filings whose stacked-cell marking (_mark_stacked_rows) differs between the old state
(heading without angle brackets, any '<' in a cell blocks the split) and the new state. Usage: python scripts/scan_r432b_angle_text_2026-12-18.py OUT_FILE SHARD_I SHARD_N"""
import re, sys
sys.path.insert(0, ".")
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from parser.xml import dart_xml_parser as P

NEW_HEAD, NEW_NEST = P._LEGACY_NOTE_HEADING, P._NESTED_TAG
def _old_head():
    alts = []
    for enc in ("utf-8", "cp949"):
        mid = "(?:(?:\\d{1,2}|가|나|다|라|마)\\.\\s*)?(?:연결|별도|개별)?\\s*재무제표(?:에\\s*대한)?\\s*주석".encode(enc)
        alts.append(rb"<(?:P|SPAN)\b[^>]*>\s*" + mid + rb"\s*(?:&cr;|\s)*</(?:P|SPAN)>")
    return re.compile(b"|".join(alts), re.DOTALL)
OLD_HEAD, OLD_NEST = _old_head(), re.compile(rb"<")

if __name__ == "__main__":
    out, i, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    with engine.connect() as c:
        rs = [r for (r,) in c.execute(text("select rcept_no from filings where is_final and rcept_no>='2014' order by 1"))][i::n]
        hits = []
        for r in rs:
            try:
                p = mps._source_path(c, r)
                if not p or not p.endswith(".xml"):
                    continue
                raw = open(p, "rb").read()
                if b"&cr;" not in raw:
                    continue
                P._LEGACY_NOTE_HEADING, P._NESTED_TAG = OLD_HEAD, OLD_NEST
                a = P._mark_stacked_rows(raw)
                P._LEGACY_NOTE_HEADING, P._NESTED_TAG = NEW_HEAD, NEW_NEST
                b = P._mark_stacked_rows(raw)
                if a != b:
                    hits.append(r)
            except Exception:
                pass
    open(out, "w").write("\n".join(hits) + ("\n" if hits else ""))
