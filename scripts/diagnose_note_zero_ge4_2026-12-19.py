"""Read-only (2026-12-19): per filing, why the R416/R434 legacy note path opens no zone. Usage: python scripts/diagnose_note_zero_ge4_2026-12-19.py RCEPT_FILE OUT_CSV
cause: not_legacy_path (R416 preconditions fail) / marker_no_zone (marker exists, no table after it) / opener_none (no opening heading)
 / kinds_ambiguous (opener seen only while 0 or 2 statement kinds were pending) / opened_but_empty / has_rows"""
import re, sys, csv
sys.path.insert(0, ".")
from loguru import logger; logger.remove()
from pathlib import Path
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from fin2.extract import legacy_notes as ln
_ORIG = ln.legacy_note_tables_with_titles
from parser.xml.dart_xml_parser import _parse_xml_file
from parser.xml.section_detector import assign_note_tables_with_titles, iter_section_elements, SEC_LEGACY_FS

_REAL = re.compile(r"^\s*\(?\d{1,2}\)?\s*[.]?\s*(?:일반\s*적?\s*사항|회사의\s*개요|지배기업의\s*개요|(?:연결)?재무제표\s*작성\s*기준|(?:중요한|유의적인)?\s*회계정책|재무위험\s*관리|현금\s*및\s*현금성자산)")


def after_statements_real_note_headings(els, body_ids):
    """Count real note headings printed after the LAST statement table (body or titled) of the XI section."""
    last = -1
    for i, (tag, el) in enumerate(els):
        if tag == "TABLE":
            txt = " ".join("".join(el.itertext()).split())
            if id(el) in body_ids or ln._STATEMENT_TITLE_TABLE.match(txt[:40]):
                last = i
    n = 0
    for tag, el in els[last + 1:]:
        if tag in ("P", "TITLE"):
            t = " ".join("".join(el.itertext()).split())
            if t and len(t) <= 400 and _REAL.match(t):
                n += 1
    return n


def diag(root, body_ids):
    if assign_note_tables_with_titles(root):
        return "not_legacy_path:has_section_notes", ""
    els = iter_section_elements(root, SEC_LEGACY_FS)
    if not els:
        return "not_legacy_path:no_XI_section", ""
    if ln._has_note_marker(els):
        got = _ORIG(root, body_ids)
        return ("has_rows" if got else "marker_no_zone"), ""
    got = ln._implicit_zones(els, body_ids)
    if got:
        return "has_rows", ""
    seen = {0: 0, 1: 0, 2: 0}
    kinds = set(); cur_open = False
    for tag, el in els:
        txt = " ".join("".join(el.itertext()).split())
        if tag == "TABLE":
            if id(el) in body_ids or ln._STATEMENT_TITLE_TABLE.match(txt[:40]):
                head = txt[:30]
                if ln._STATEMENT_NAME.search(head):
                    kinds.add("c" if "연결" in head else "s")
            continue
        if tag == "P" and txt and len(txt) <= ln._MARKER_MAX_LEN and ln._STATEMENT_KIND_HEAD.match(txt):
            kinds = {"c" if "연결" in txt else "s"}; continue
        if txt and tag in ("P", "TITLE") and ln._implicit_opener(txt):
            seen[min(len(kinds), 2)] += 1
    real = after_statements_real_note_headings(els, body_ids)
    tag = f"real_note_headings_after_statements={real}"
    if sum(seen.values()) == 0:
        return "opener_none", tag
    return ("kinds_ambiguous_real_notes" if real else "supplementary_only_notes_not_printed"), f"{tag} opener_with_0kinds={seen[0]} 1kind={seen[1]} 2kinds={seen[2]}"

if __name__ == "__main__":
    from fin2.extract import report_lines as rl
    cap = {}
    orig = _ORIG
    def spy(root, ids):
        # diagnose NOW: id() of body tables is only valid while the extractor holds the tables (lxml proxies are recycled)
        cap["diag"] = diag(root, ids)
        return orig(root, ids)
    ln.legacy_note_tables_with_titles = spy
    rs = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    with engine.connect() as c, open(sys.argv[2], "w", newline="") as f:
        w = csv.writer(f); w.writerow(["rcept_no", "cause", "detail"])
        for r in rs:
            cap.clear()
            p = mps._source_path(c, r)
            row = c.execute(text("select corp_code,fiscal_year,fiscal_period from filings where rcept_no=:r"), {"r": r}).first()
            rl.extract_report_lines(p, rcept_no=r, corp_code=row[0], report_fiscal_year=row[1], report_fiscal_period=row[2], include_notes=True)
            if "diag" not in cap:
                w.writerow([r, "not_legacy_path", "R416 preconditions (section notes found / no body ids / fiscal year)"]); continue
            w.writerow([r, *cap["diag"]])
