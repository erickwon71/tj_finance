"""R424 - a note row whose label-area cell is a physical BLANK next to a ROWSPAN label cell of the row above
('제주축산농협' | '운전자금' ... / '' | 5.14 | 2,460,000) is dropped as a blank-label row: it is no R166 continuation
row (it has its own cell in the label area), so the inherited label was never used (20230515001899 table 90)."""
from __future__ import annotations

from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>차입금 내역 (단위: 천원)</P>
<TABLE>
<TR><TD>차입처</TD><TD>차입내역</TD><TD>이자율(%)</TD><TD>당기</TD><TD>전기</TD></TR>
<TR><TD ROWSPAN="2">제주축산농협</TD><TD>운전자금</TD><TD>5.14</TD><TD>760,000</TD><TD>820,000</TD></TR>
<TR><TD></TD><TD>5.14</TD><TD>2,460,000</TD><TD>2,460,000</TD></TR>
<TR><TD>일반자금</TD><TD>2.00</TD><TD>15,000</TD><TD>15,000</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _lines(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    return extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)


def test_blank_own_cell_row_is_loaded_with_the_inherited_label(tmp_path):
    vals = {l.value_won for l in _lines(tmp_path) if l.statement == "note" and l.label_raw.startswith("제주축산농협")}
    assert 2460000000 in vals and 760000000 in vals
