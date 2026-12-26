"""R449: a note cell that starts with an amount and goes on with unreadable print keeps its row (value_raw only)."""
from __future__ import annotations

import pytest

import fin2.extract.report_lines as rl


@pytest.mark.parametrize("text", [
    "61,910,416USD 9,600,0000", "7,960,000 USD1,786 ,704", "4,191,159USD  3.989.300.04", "14,325,000 및USD 250,000",
    "10,103,392(USD 8,987,983\n.00\n)", "188,400,000,000+$18,000,000", "1,166.4원 (USD당 누적이익 100원도달시 해지)",
    "6,930원(단, 시가를 하회하는 발행가액으로 유상증자를 하는 경우 등 기타 사채발행계약서에 정한 기준에 따라 전환가격은 조정될 수 있음)", "1,163.00원/USD",
    "11,419,423(당사청구금액 : 5,651,472원)", "1316303 (596615)", "1609768USD 12,760,000", "160 ,130 (EUR 122,800)",
])
def test_kept(text):
    assert rl.is_amount_first_cell(text)


@pytest.mark.parametrize("text", [
    "USD 1,000,000", "111,583,264,388(VND)", "500,000 USD K", "9,000,000USD", "3,600천PHP", "12,345", "(12,345)", "12345",
    "10,103,392\n(USD 8,987,983.00)", "93,916 주", "3.288% ~ 5.126%", "당분기말 현재 8,381,502주", "2020.03.30 ~ 2021.03.30", "", None,
])
def test_not_touched(text):
    assert not rl.is_amount_first_cell(text)


XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>보증 내역 (단위 : 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>보증금액</TD><TD>실행금액</TD></TR>
<TR><TD>갑은행</TD><TD>650,000</TD><TD>400,000</TD></TR>
<TR><TD>합계</TD><TD>7,960,000 USD1,786 ,704</TD><TD>USD 1,000,000</TD></TR>
</TABLE>
</SECTION-2></SECTION-1>
</BODY></DOCUMENT>
"""


def _rows(tmp_path):
    path = tmp_path / "20170515002645.xml"
    path.write_text(XML, encoding="utf-8")
    return {(r.label_raw, r.col_index): (r.value_won, r.value_raw) for r in rl.extract_report_lines(
        path, rcept_no="20170515002645", corp_code="00000000", report_fiscal_year=2017,
        report_fiscal_period="Q1", include_notes=True) if r.statement == "note"}


def test_row_is_kept_without_a_value(tmp_path):
    rows = _rows(tmp_path)
    assert rows[("합계", 0)] == (None, "7,960,000 USD1,786 ,704")
    assert ("합계", 1) not in rows                                  # a lone foreign amount: R444 decision
    assert rows[("갑은행", 0)] == (650_000_000, None)


def test_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R449_AMOUNT_FIRST_CELL", False)
    assert ("합계", 0) not in _rows(tmp_path)
