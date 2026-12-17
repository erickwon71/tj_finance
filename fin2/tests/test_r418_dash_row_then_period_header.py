"""R418 - a dash-only row ('액면이자율 | - | - | -') followed by the period header row ('| 당반기말 | 전기말 | ...') stays in the
header, so the value columns carry their period word and R411 drops the prior-period (전기말) columns."""
from __future__ import annotations

from fin2.extract import report_lines as rl
from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>사채의 내역 (단위: 천원)</P>
<TABLE>
<TR><TH>종류</TH><TH COLSPAN="2">제13회 전환사채</TH><TH COLSPAN="2">제14회 교환사채</TH></TR>
<TR><TD>발행일자</TD><TD COLSPAN="2">2015-04-13</TD><TD COLSPAN="2">2015-05-13</TD></TR>
<TR><TD>액면이자율</TD><TD COLSPAN="2">-</TD><TD COLSPAN="2">-</TD></TR>
<TR><TD></TD><TD>당반기말</TD><TD>전기말</TD><TD>당반기말</TD><TD>전기말</TD></TR>
<TR><TD>발행금액</TD><TD>10,000,000</TD><TD>20,000,000</TD><TD>1,000,000</TD><TD>5,000,000</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="Q2", include_notes=True)
    return [l for l in lines if l.statement == "note" and l.label_raw == "발행금액"]


def test_period_row_after_a_dash_row_is_in_the_column_path_and_prior_columns_are_dropped(tmp_path):
    rows = _rows(tmp_path)
    assert sorted(l.value_won for l in rows) == [1000000000, 10000000000]      # only the 당반기말 columns
    assert all(l.col_label.endswith(">당반기말") for l in rows)
    assert not any("-" == p for l in rows for p in l.col_label.split(">"))     # the dash row is no path level


def test_switch_off_keeps_the_old_reading(tmp_path):
    rl._R418_DASH_ROW_THEN_PERIOD_HEADER = False
    try:
        rows = _rows(tmp_path)
    finally:
        rl._R418_DASH_ROW_THEN_PERIOD_HEADER = True
    assert len(rows) == 4                                                       # prior columns loaded as current


def test_dash_row_not_followed_by_a_period_row_is_unchanged():
    from types import SimpleNamespace as C
    def cell(t): return C(text=t, inherited=False)
    assert rl._is_dash_only_row([cell("합계"), cell("-"), cell("-")]) is True
    assert rl._is_dash_only_row([cell("합계"), cell("-"), cell("1,000")]) is False
    assert rl._is_period_word_row([cell(""), cell("당반기말"), cell("전기말")]) is True
    assert rl._is_period_word_row([cell("구분"), cell("당반기말"), cell("전기말")]) is True      # corner word
    assert rl._is_period_word_row([cell("1,000"), cell("당반기말"), cell("전기말")]) is False
    assert rl._is_period_word_row([cell(""), cell("당반기말")]) is False                        # one period word is not a header row
    assert rl._is_period_word_row([cell(""), cell("당반기말"), cell("1,000")]) is False
