"""R427-b (2026-12-23) - the first line of a stacked note cell may carry its own '원' ('42,800원&cr;2018년 2월 20일을 기산일로…',
교환가격 in a 전환사채 note: 20200515000912 table 47). R427 only accepted a bare grouped amount on the first line."""
from __future__ import annotations

import fin2.extract.report_lines as rl
import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines, split_amount_with_tail

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>전환사채 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>내용</TD></TR>
<TR><TD>액면금액</TD><TD>40,500,000</TD></TR>
<TR><TD>교환가격</TD><TD>42,800원&cr;2018년 2월 20일을 기산일로 하여&cr;(1) 교환 주식 1 발행주가&cr;(2) 교환 주식 최근 발행주가</TD></TR>
<TR><TD>비고</TD><TD>5,000원&cr;설명 글자만</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _got(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000002", report_fiscal_year=2024,
                                 report_fiscal_period="FY", include_notes=True)
    return {(l.label_raw, l.col_index): l for l in lines if l.statement == "note"}


def test_first_line_won_amount_is_read_unscaled(tmp_path):
    got = _got(tmp_path)
    row = got[("교환가격", 0)]
    assert row.value_won == 42800                       # own '원': the table unit (천원) is not applied
    assert "2018년" in (row.value_raw or "")             # the whole print stays
    assert ("비고", 0) not in got or got[("비고", 0)].value_won is None   # no later amount: not read (R444: row kept, value_raw only)
    assert got[("액면금액", 0)].value_won == 40500000000


def test_split_amount_with_tail_won_first_line():
    f = split_amount_with_tail
    assert f("42,800원\n2018년 2월 20일") == "42,800"
    assert f("42,800원 서울") is None
    assert f("5,000 3,000 2,000") is None


def test_won_suffix_switch_off(tmp_path):
    rl._R427B_WON_SUFFIX = False
    dp._R427B_WON_SUFFIX = False
    try:
        got = _got(tmp_path)
        assert ("교환가격", 0) not in got or got[("교환가격", 0)].value_won is None   # not read (R449: row kept, value_raw only)
    finally:
        rl._R427B_WON_SUFFIX = True
        dp._R427B_WON_SUFFIX = True


def test_won_suffix_in_both_file_encodings():
    for enc in ("utf-8", "cp949"):
        raw = '<TR><TD>교환가격</TD><TD>42,800원&cr;2018년 2월</TD></TR>'.encode(enc)
        assert dp._R427_FIRST_WON.search(raw.split(b"<TD>")[2]) is not None
