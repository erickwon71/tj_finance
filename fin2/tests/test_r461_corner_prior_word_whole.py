"""R461 (2026-12-27): a prior-period word in the header corner names the whole table.

(a) 와이투솔루션 20220516001650: a value column without a header of its own stayed current while its siblings were
dropped. (b) 서울바이오시스 20250319001111 / 탑엔지니어링 20210318000619: '전기 | 회사명 | ...' and
'전 기 | 지분율 | ...' span two label columns, so the word was not read at all.
Run: pytest fin2/tests/test_r461_corner_prior_word_whole.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402

UNIT = "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
# (a) the last value column has no header text
NO_HEADER_COL = (UNIT +
                 "<TABLE><TR><TH>전기말</TH><TH>원가</TH><TH>합계</TH><TH></TH></TR>"
                 "<TR><TD>매입채무</TD><TD>1,111</TD><TD>2,222</TD><TD>3,333</TD></TR>"
                 "<TR><TD>합 계</TD><TD>4,444</TD><TD>5,555</TD><TD>6,666</TD></TR></TABLE>")
# (b) two label columns: section name and company name
STUBS = (UNIT +
         "<TABLE><TR><TH>전 기</TH><TH>회사명</TH><TH>기초</TH><TH>전기말</TH></TR>"
         "<TR><TD>종속기업</TD><TD>가나</TD><TD>1,111</TD><TD>2,222</TD></TR>"
         "<TR><TD>공동기업</TD><TD>다라</TD><TD>4,444</TD><TD>5,555</TD></TR></TABLE>")
CURRENT_STUBS = STUBS.replace("전 기</TH>", "당 기</TH>").replace("전기말", "기말")
# a header that also names the current period is no prior-period table
MIXED_STUBS = STUBS.replace("<TH>기초</TH>", "<TH>당기</TH>")


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000006", corp_code="99000006",
                                 report_fiscal_year=2014, report_fiscal_period="FY", include_notes=True)
    return sorted(l.value_won for l in lines if l.statement == "note" and l.value_won is not None)


def test_headerless_column_follows_the_corner_word(tmp_path):
    assert _values(tmp_path, NO_HEADER_COL) == []


def test_corner_word_beside_a_stub_header(tmp_path):
    assert _values(tmp_path, STUBS) == []


def test_current_and_mixed_tables_are_kept(tmp_path):
    assert 1_111_000 in _values(tmp_path, CURRENT_STUBS)
    assert 1_111_000 in _values(tmp_path, MIXED_STUBS)


def test_switches_off_restore_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R461_HEADERLESS_COLUMNS", False)
    monkeypatch.setattr(rl, "_R461_CORNER_WORD_WITH_STUB_HEADERS", False)
    assert 3_333_000 in _values(tmp_path, NO_HEADER_COL)
    assert 1_111_000 in _values(tmp_path, STUBS)
