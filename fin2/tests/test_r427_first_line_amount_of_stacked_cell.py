"""R427 (user decision A, 2026-12-17) - a note cell stacked over several lines whose first line is one grouped amount and
whose later lines print other amounts or remarks ('3,600,000 &cr;(중소기업진흥공단, 선순위)&cr;13,400,000&cr;(중소기업은행,
후순위)', 20171110000111 table 90) was read as None (R1: several amounts in a cell) and left no row. The first line is the
printed amount of the cell and is read; the later lines are not stored; the whole print stays in value_raw."""
from __future__ import annotations

from fin2.extract.report_lines import extract_report_lines, split_amount_with_tail

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>담보제공자산 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>장부금액</TD><TD>담보설정금액</TD></TR>
<TR><TD>토지</TD><TD>3,197,191</TD><TD>3,600,000 &cr;(중소기업진흥공단, 선순위)&cr;13,400,000&cr;(중소기업은행, 후순위)</TD></TR>
<TR><TD>건물</TD><TD>1,000</TD><TD>177,000 &cr;25,799 (USD 23,000)</TD></TR>
<TR><TD>기계</TD><TD>2,000</TD><TD>5,000&cr;설명 글자만</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def test_first_line_amount_is_read(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000001", corp_code="99000001", report_fiscal_year=2024,
                                 report_fiscal_period="FY", include_notes=True)
    got = {(l.label_raw, l.col_index): l.value_won for l in lines if l.statement == "note"}
    assert got[("토지", 1)] == 3600000000 and got[("건물", 1)] == 177000000
    assert got.get(("기계", 1)) is None                # no later amount: not read (R444: the row is kept, value_raw only)


def test_split_amount_with_tail_first_line():
    f = split_amount_with_tail
    assert f("3,600,000 \n(공단),13,400,000(은행)") == "3,600,000"
    assert f("5,000 3,000 2,000") is None              # side by side on ONE line: R1 stays
    assert f("5,000 서울") is None


def test_multi_line_label_row_is_left_alone(tmp_path):
    xml = XML.replace("<TR><TD>기계</TD>", "<TR><TD>설비자산&cr;(정부보조금)</TD><TD>1</TD><TD>(59,521)&cr;33,434 &cr;(주)</TD></TR>\n<TR><TD>기계</TD>")
    p = tmp_path / "n.xml"
    p.write_text(xml, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000001", report_fiscal_year=2024,
                                 report_fiscal_period="FY", include_notes=True)
    assert not any(l.value_won in (59521000, -59521000) for l in lines if l.statement == "note")
