"""R427-c (2026-12-24) - a stacked note cell '25,500,000 &cr;4매' (first line = grouped amount, only later line = a count with a unit)
inside one plain <SPAN> wrapper (합계 row of a 담보제공자산 table: 감성코퍼레이션 20141114000750 / 20140814000438)."""
from __future__ import annotations

import fin2.extract.report_lines as rl
import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines, split_amount_with_tail

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>담보제공자산 (단위: 원)</P>
<TABLE>
<TR><TD>구분</TD><TD>내용</TD><TD>금액</TD></TR>
<TR><TD>골프회원권</TD><TD>4매 &cr;3,300,000</TD><TD>1,000</TD></TR>
<TR><TD>합 계</TD><TD>
<SPAN>25,500,000 &cr;4매 </SPAN>
</TD><TD>2,000</TD></TR>
<TR><TD>비고</TD><TD>7,000 &cr;설명 글자만</TD><TD>3,000</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _got(tmp_path, xml=XML):
    p = tmp_path / "n.xml"
    p.write_text(xml, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000003", report_fiscal_year=2024,
                                 report_fiscal_period="FY", include_notes=True)
    return {(l.label_raw, l.col_index): l for l in lines if l.statement == "note"}


def test_span_wrapped_amount_with_count_tail_is_read(tmp_path):
    got = _got(tmp_path)
    row = got[("합 계", 0)]
    assert row.value_won == 25500000                    # table unit 원
    assert "4매" in (row.value_raw or "")                # the whole print stays
    assert got[("합 계", 1)].value_won == 2000
    assert ("비고", 0) not in got or got[("비고", 0)].value_won is None   # a text line is not a count: not read (R444: row kept, value_raw only)


def test_split_amount_with_tail_count_line():
    f = split_amount_with_tail
    assert f("25,500,000\n4매") == "25,500,000"
    assert f("25,500,000\n4매 설명") is None
    assert f("25,500,000\n약 4개월") is None


def test_switch_off(tmp_path):
    rl._R427C_SPAN_AND_COUNT = False
    dp._R427C_SPAN_AND_COUNT = False
    try:
        assert ("합 계", 0) not in _got(tmp_path)
    finally:
        rl._R427C_SPAN_AND_COUNT = True
        dp._R427C_SPAN_AND_COUNT = True


def test_both_encodings():
    for enc in ("utf-8", "cp949"):
        td = '<TD>\n<SPAN>25,500,000 &cr;4매 </SPAN>\n</TD>'.encode(enc)
        raw = b"<TR><TD>x</TD>" + td + b"</TR>"
        m = dp._CELL_BLOCK.findall(raw)[1]
        assert dp._R427C_COUNT_TAIL.fullmatch(m[1].split(b"&cr;")[1])
