"""Read-only classification (2026-12-19): why an ACTIVE filing of fiscal year 2014+ still has no note rows after R416/R434.
Usage: python scripts/classify_note_zero_rows_2026-12-19.py RCEPT_FILE OUT_CSV     (one rcept_no per line; writes rcept,class,attach_phrase)
Classes: viewer (web-view print) / noXI (no 'XI. 재무제표 등' section) / XI_statements_only / XI_headings_1_3 / XI_headings_4plus
attach_phrase=1: the document itself says the notes are in the attached review/audit report."""
import re, sys
sys.path.insert(0, ".")
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps

ATT = re.compile(r'첨부(?:된|한)?[\s\xa0]*[^<>]{0,60}(?:검토|감사)보고서[^<>]{0,60}주석|주석[^<>]{0,60}첨부(?:된|한)?[^<>]{0,50}(?:검토|감사)보고서|주석[은는을]?\s*(?:[^<>]{0,20})?첨부')
KW = ['일반\\s*사항', '회사의\\s*개요', '지배기업의\\s*개요', '보고기업', '회계정책', '작성\\s*기준', '현금\\s*및\\s*현금성자산', '특수관계자', '법인세', '주당\\s*(?:이익|순이익|손익)', '우발', '금융\\s*상품', '매출채권', '유형자산', '재고자산', '차입금']
NH = re.compile(r'(?:>|;|\n|&cr;)\s*\(?\d{1,2}\)?\s*[.]\s*(?:\(주\d?\)\s*)?(?:[가-힣A-Za-z ]{0,12})?(' + '|'.join(KW) + ')')
XI = re.compile(r'<TITLE[^>]*>\s*XI\.[^<]*<')
XII = re.compile(r'<TITLE[^>]*>\s*XII\.[^<]*<')

if __name__ == "__main__":
    rs = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    with engine.connect() as c, open(sys.argv[2], "w") as f:
        f.write("rcept_no,class,attach_phrase\n")
        for r in rs:
            p = mps._source_path(c, r)
            raw = open(p, 'rb').read()
            try:
                s = raw.decode('utf-8')
            except UnicodeDecodeError:
                s = raw.decode('cp949', errors='ignore')
            m = XI.search(s)
            nk = -1
            if m:
                e = XII.search(s, m.end())
                z = s[m.end():(e.start() if e else len(s))]
                nk = len({re.sub(r'\s+', '', x.group(1)) for x in NH.finditer(z)})
            k = ("viewer" if ".viewer." in p else "noXI" if nk < 0 else "XI_headings_4plus" if nk >= 4
                 else "XI_headings_1_3" if nk >= 1 else "XI_statements_only")
            f.write(f"{r},{k},{int(bool(ATT.search(s)))}\n")
