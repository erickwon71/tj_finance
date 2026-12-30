"""R493 (2026-12-30) - SYTS 20200330004179 table 92: the summary row '환산이익&cr;환산손실&cr;통화선도평가이익&cr;통화선도평가손실'
prints a lone dash in the foreign-currency cells and four stacked amounts in the gain/loss cell. The lone dash did not carry
four lines, so the row stayed unsplit and only the first amount was read."""
from __future__ import annotations

import parser.xml.dart_xml_parser as dp
import fin2.extract.report_lines as rl
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>외화자산 환산내역 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>외화금액</TD><TD>원화금액</TD><TD>환산손익</TD></TR>
<TR><TD>단기차입금</TD><TD>10,669,472</TD><TD>12,353,115</TD><TD>172,671</TD></TR>
"""
TAIL = "</TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"
ROW = ("<TR><TD>환산이익&cr;환산손실&cr;통화선도평가이익&cr;통화선도평가손실</TD><TD>-</TD><TD>-</TD>"
       "<TD>174,471&cr;(9,098)&cr;-&cr;(24,280)</TD></TR>\n")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000001", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {(l.label_raw, l.value_won) for l in lines if l.statement == "note"}


def test_each_line_becomes_its_own_row(tmp_path):
    vals = _rows(tmp_path, ROW)
    assert {("환산이익", 174471000), ("환산손실", -9098000), ("통화선도평가손실", -24280000)} <= vals


def test_switch_off_keeps_the_row_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_R493_LONE_DASH_TALL_STACK", False)
    monkeypatch.setattr(rl, "_R493_LONE_DASH_TALL_STACK", False)
    assert ("환산손실", -9098000) not in _rows(tmp_path, ROW)


def test_a_one_line_amount_cell_still_blocks_the_split():
    row = ROW.replace("<TD>-</TD><TD>-</TD>", "<TD>1,234</TD><TD>-</TD>")
    assert dp._R296_MARK not in dp._mark_stacked_rows((HEAD + row + TAIL).encode())
