"""R518 (2027-01-01, order 0047): '18.500원' - a dot in the thousands position of a cell that prints its own won unit.

R160 keeps an unproven '.'-broken cell as value NULL + printed text, but its pattern wanted a bare number, so the 원 suffix let
the cell through and 네패스 20210322001190 (note table 35, 행사가격) was stored as 19 won.
"""
from __future__ import annotations

import pytest

import parser.xml.table_extractor as te
from fin2.extract.report_lines import extract_report_lines
from parser.xml.table_extractor import unresolved_dot_cell_indices


@pytest.mark.parametrize("cell", ["18.500원", "8.827 원", "13.057원/주", "(1.234원)", "(1.234)원", "1,234.500원", "1.000원"])
def test_thousands_shape_with_won_suffix_is_unreadable(cell):
    assert unresolved_dot_cell_indices([cell], "행사가격") == [0]


@pytest.mark.parametrize("cell", ["0.025원", "10.0466원", "6,149.72원/주", "1,161.20원", "18,500원", "18.500천원", "18.500주", "18.5원"])
def test_printed_decimals_and_other_units_stay(cell):
    assert unresolved_dot_cell_indices([cell], "행사가격") == []


def test_eps_row_stays_out():
    assert unresolved_dot_cell_indices(["18.500원"], "기본주당이익") == []


def test_base_price_and_exchange_rate_rows_stay():
    assert unresolved_dot_cell_indices(["1.008원"], "기준가") == []
    assert unresolved_dot_cell_indices(["9.123원"], "JPY 환율") == []
    assert unresolved_dot_cell_indices(["18.500원"], "기준가격") == [0]
    assert unresolved_dot_cell_indices(["1.008원", "8.827원"], "펀드", frozenset({0})) == [1]


def test_base_price_column_keeps_its_decimal(tmp_path):
    # 20210318001242 note table 110: 720,000 (thousand) x 1.008 = 725,857, the printed fair value
    rows = _note_rows(tmp_path, "1.008원", header="기준가")
    assert rows["행사가격"][0] == 1 and str(rows["행사가격"][1]) == "1.008"


def _note_rows(tmp_path, cell, header="당기말"):
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           f"<P>(단위: 천원)</P><TABLE><THEAD><TR><TH>구분</TH><TH>{header}</TH></TR></THEAD><TBODY>"
           "<TR><TD>액면금액</TD><TD>1,200,000</TD></TR>"
           f"<TR><TD>행사가격</TD><TD>{cell}</TD></TR></TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "p.xml"
    p.write_text(xml, encoding="utf-8")
    lines = extract_report_lines(str(p), rcept_no="20210322001190", corp_code="00227333", report_fiscal_year=2020,
                                 report_fiscal_period="FY", include_notes=True)
    return {l.label_raw: (l.value_won, l.value_exact, l.value_raw) for l in lines if l.statement == "note"}


def test_note_row_is_kept_with_the_print(tmp_path):
    rows = _note_rows(tmp_path, "18.500원")
    assert rows["행사가격"] == (None, None, "18.500원")
    assert rows["액면금액"][0] == 1_200_000_000


def test_switch_off_restores_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(te, "_R518_DOT_GROUP_OWN_WON", False)
    assert _note_rows(tmp_path, "18.500원")["행사가격"][0] == 19
