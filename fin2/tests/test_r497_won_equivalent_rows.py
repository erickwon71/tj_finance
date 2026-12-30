"""R497 (2026-12-31): a row that says its amounts are won ('원화환산금액') is read in the table's won unit in a currency column too;
foreign-amount rows, foreign-amount columns and rate columns stay non-monetary."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.extract.units as u  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402


@pytest.mark.parametrize("label,unit", [
    ("외화금융자산, 원화환산금액", 0), ("원화환산액", 0), ("합계(원화 환산액)", 0), ("외화자산>원화 환산 금액", 0), ("약정금액, 원화금액", 0),
    ("외화금융자산, 원화환산금액(천원)", 1_000), ("원화금액 (단위: 백만원)", 1_000_000), ("외화금융부채, 원화환산금액(*1)", 0),
    ("원화환산합계액", 0), ("원화상당액", 0), ("원화환산금액(부채)", 0), ("보증한도금액, 원화환산금액, USD", 0),
    ("외화금융자산, 원화환산금액>현금성자산", 0),
])
def test_rows_that_say_won(label, unit):
    assert u.won_equivalent_row_unit(label) == unit


@pytest.mark.parametrize("label", [
    "외화금융자산, 외화금액", "외화금융자산, 기초통화금액 [USD, 천]", "외화환산이익", "원화환산율", "원화 환율 10% 상승", "KRW", "원화지급보증",
    "외화금융자산, 원화환산금액, USD [USD, 천]", "원화환산금액>USD", "원화환산금액>적용환율", "원화환산금액>외화금액", "합계", "", None,
])
def test_other_rows(label):
    assert u.won_equivalent_row_unit(label) is None


@pytest.mark.parametrize("label,only", [
    ("당기말>USD", True), ("(단위: 천원)>외화예금>기능통화 또는 표시통화>USD", True), ("지급보증>USD 205,000,000", True), ("외화자산:", True),
    ("외화금액", False), ("당기말>외화금액(USD)", False), ("계약금액(USD)", False), ("USD>적용환율", False), ("USD>이자율(%)", False),
    ("USD>주식수", False), ("당기말", False), (None, False),
])
def test_currency_is_the_only_mark(label, only):
    assert u.column_mark_is_currency_only(label) is only


def test_declaration_has_to_name_one_won_unit():
    def unit(decl, raw="1,000", row="원화환산액"):
        return u.ColumnUnits.from_declaration(decl, {0: "USD"}).won_equivalent_unit(row, 0, raw)
    assert unit("(단위: 천원)") == (1_000, "declared")
    assert unit("(단위: 천USD, 천원)") == (1_000, "col_money")
    assert unit("(단위: USD, 원, 천원)") is None
    assert unit("(단위: USD)") is None
    assert unit(None) is None
    assert unit("(단위: 천원)", raw="1,289.40") is None
    assert unit("(단위: 천원)", row="원화환산금액(백만원)") is None


_DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE ATOC="Y">III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE ATOC="Y">3. 연결재무제표 주석</TITLE>
<P>5. 외화금융자산</P>
<TABLE><TBODY><TR><TD>(단위: 천원)</TD></TR></TBODY></TABLE>
<TABLE><THEAD><TR><TH>구 분</TH><TH>USD</TH><TH>JPY</TH><TH>그 밖의 통화</TH></TR></THEAD>
<TBODY>
<TR><TD>외화금융자산, 외화금액</TD><TD>98,285</TD><TD>72,452</TD><TD>1,000</TD></TR>
<TR><TD>외화금융자산, 원화환산금액</TD><TD>141,027</TD><TD>(662)</TD><TD>158,177</TD></TR>
<TR><TD>적용환율</TD><TD>1,434</TD><TD>9</TD><TD>-</TD></TR>
</TBODY></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "20990101000001.xml"
    p.write_text(_DOC, encoding="utf-8")
    rows = [l for l in extract_report_lines(p, rcept_no="20990101000001", corp_code="00000000", report_fiscal_year=2025,
                                            report_fiscal_period="FY", include_notes=True) if l.statement == "note"]
    return {(l.label_raw, l.col_label.split(">")[-1]): (l.value_won, l.value_raw, l.unit_source) for l in rows}


def test_extraction(tmp_path):
    got = _rows(tmp_path)
    assert got[("외화금융자산, 원화환산금액", "USD")] == (141_027_000, None, "declared")
    assert got[("외화금융자산, 원화환산금액", "JPY")] == (-662_000, None, "declared")
    assert got[("외화금융자산, 원화환산금액", "그 밖의 통화")] == (158_177_000, None, "declared")
    assert got[("외화금융자산, 외화금액", "USD")] == (None, "98,285", "non_monetary")
    assert got[("적용환율", "USD")] == (None, "1,434", "non_monetary")


def test_switch_off_restores_old_reading(monkeypatch, tmp_path):
    monkeypatch.setattr(u, "_R497_WON_EQUIVALENT_ROWS", False)
    assert _rows(tmp_path)[("외화금융자산, 원화환산금액", "USD")] == (None, "141,027", "non_monetary")
