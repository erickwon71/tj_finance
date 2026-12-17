"""R420 - the '투입변수의 범위' column of a fair-value table prints valuation inputs (기준가 1,121.66), not amounts.
R158 read '1,121.66' next to the amount '1,121,660' (same row) as a dot-broken thousands cell and stored 1,121,660,000 won
(라이노스레버리지펀드1호, 20200515000184 table 83). R293 (no '.'-restoration in a non-money column) now covers the column."""
from __future__ import annotations

from fin2.extract import units
from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>공정가치 평가 (단위: 천원)</P>
<TABLE>
<TR><TD>구 분</TD><TD>금액</TD><TD>가치평가법</TD><TD>유의적이지만 관측가능하지 않은 투입변수의 범위</TD></TR>
<TR><TD>라이노스펀드</TD><TD>1,121,660</TD><TD>기준가</TD><TD>1,121.66</TD></TR>
<TR><TD>신주인수권부사채</TD><TD>613,097</TD><TD>LSMC 모형</TD><TD>14.12%</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000005", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note" and l.label_raw == "라이노스펀드"]


def test_range_column_keeps_the_printed_decimal(tmp_path):
    rows = _rows(tmp_path)
    by_col = {l.col_index: l for l in rows}
    assert by_col[0].value_won == 1121660000
    assert all(l.value_won != 1121660000 for l in rows if l.col_index != 0)       # the 1,121.66 cell is not restored to 1,121,660


def test_column_marker():
    assert units.column_is_non_money("(단위: 천원)>유의적이지만관측가능하지 않은투입변수의 범위>채무상품:")
    assert not units.column_is_non_money("(단위: 천원)>금액>채무상품:")


def test_r422_currency_code_columns_are_non_money():
    # '적용환율' row: MXN 1279.25 was stored as 1,279 won (20180515001879 table 75)
    assert units.column_is_non_money("(단위: 원)>MXN")
    assert units.column_is_non_money("(단위: 원)>AUD")
    assert not units.column_is_non_money("PT. CHANGSHIN TRY CO")      # TRY, PEN, CLP, COP are ordinary words: not listed
    assert not units.column_is_non_money("ENTRY")                    # letters around the code: no match
    assert not units.column_is_non_money("당기말")
