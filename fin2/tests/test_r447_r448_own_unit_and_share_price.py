"""R447: a note row / column that prints its own unit is read in it. R448: an unmarked price of one share is in won."""
from __future__ import annotations

import pytest

from fin2.extract import units as u
from fin2.extract.report_lines import extract_report_lines


@pytest.mark.parametrize("label", [
    "1주당 발행금액(원)", "전환가액 (원/주)", "행사가격(원)(주3)", "현재 행사가격(단위:원)(*2)", "주당 액면가액 (단위: 원/주)",
    "전환사채>3. 권면총액(원)", "발행금액(원)", "가입자수당 거래금액 (단위: 원)", "행사가격(원)(*1)",
])
def test_row_with_its_own_won_mark(label):
    assert u.row_label_own_unit(label) == "won"


@pytest.mark.parametrize("label", [
    "산업은행 등(원)", "합          계(원)", "보증금액(원)", "행사가격", "전환가액(천원)", "발행주식수(주)",
    "당사가 발행한 전환사채의 전환가액은 다음과 같으며 시가 하락에 따라 조정될 수 있습니다 행사가격(원)", "", None,
])
def test_row_without_a_usable_won_mark(label):
    assert u.row_label_own_unit(label) != "won"


def test_column_unit_beats_the_table_unit():
    cu = u.ColumnUnits.from_declaration("(단위 : 천원)", {
        0: "권면금액 (단위:천원)", 1: "전환가액 (단위:원)", 2: "(단위 : 천원)>당기말>주당시장가격(단위 : 원)", 3: "(단위: 천원)>장부금액",
        4: "산업은행(원)", 5: "1(단위: 원)>당기말"})
    assert [cu.multiplier(i) for i in range(6)] == [1000, 1, 1, 1000, 1000, 1000]


def test_larger_column_unit_only_when_the_table_unit_is_won():
    # '공정가치(단위:천원)' beside a won column: the table multiplier came from the first column header
    assert u.ColumnUnits.from_declaration("(단위: 원)", {0: "공정가치(단위:천원)"}).multiplier(0) == 1000
    # 20170330000283: a 천원 table with a '백만원' column header, printed in 천원
    assert u.ColumnUnits.from_declaration("(단위: 천원)", {0: "공정가치(단위: 백만원)"}).multiplier(0) == 1000


def test_undeclared_and_foreign_tables_stay():
    assert u.ColumnUnits.from_declaration(None, {0: "행사가격(원)"}).multiplier(0) is None
    assert u.ColumnUnits.from_declaration("(단위: 천USD)", {0: "행사가격(원)"}).multiplier(0) == 1000


@pytest.mark.parametrize("row,col,printed,mult", [
    ("전환가격(주1)", "제3회", 5313, 1000), ("주당 액면가액", "보통주", 500, 1000), ("1주당 배당금", "당기", 30, 1000),
    ("4회차>2023-12-20", "(단위:천원)>전환가액", 5086, 1000), ("부여", "당 기>가중평균행사가격", 4400, 1000),
    ("행사가격", "2호>이항모형", 153450, 10**6), ("주당 액면가액", "우선주", 5, 10**6), ("주가", "8차", 12100, 1000),
])
def test_unmarked_share_price(row, col, printed, mult):
    assert u.unmarked_share_price(row, col, printed, mult) is True


@pytest.mark.parametrize("row,col,printed,mult", [
    ("주당 액면가액", "보통주", 5, 1000),                                   # printed in 천원: 5,000 won
    ("행사가격", "1차", 165, 1000),                                         # 165,000 won is possible: undecided
    ("행사가격 (액면가액)", "제주에코텍", 898495, 1000),                    # a put option on a whole stake
    ("2019.09.30>조기상환청구", "(단위:천원,주)>행사가액", 19000, 1000),    # the amount redeemed
    ("5회차 전환사채>2020.10.12", "전환가액", 140000, 1000),                # the amount converted
    ("합 계", "전환조건>전환가액", 24930, 10**6), ("장부금액", "당분기>행사가격", 25526, 10**6),
    ("전환사채", "주가>10% 상승", 157817, 1000), ("주가>10% 하락", "당기말", 5000, 1000),
    ("주가", "(단위: 백만원)>당분기말", 267906, 10**6),                       # market risk of a securities company
    ("기본주당이익 계산에 사용된 순이익", "당기", 5000, 1000), ("외주가공비", "당기", 5000, 1000),
    ("발행가액", "당기", 5000, 1000), ("주당배당금(당기와 전기: 25원)", "당기", 1374315, 1000),
    ("행사가격", "1차", 5000, 1), ("행사가격", "1차", 5000, None),
])
def test_not_an_unmarked_share_price(row, col, printed, mult):
    assert u.unmarked_share_price(row, col, printed, mult) is False


def test_conversion_amount_column_next_to_a_price_column():
    cols = ["전환일", "전환가격", "전환주식수", "전환가액"]
    assert u.unmarked_share_price("2023-03-30", "전환가액", 35000, 1000, cols) is False


def test_switches(monkeypatch):
    monkeypatch.setattr(u, "_R447_OWN_UNIT_MARK", False)
    monkeypatch.setattr(u, "_R448_UNMARKED_SHARE_PRICE", False)
    assert u.row_label_own_unit("행사가격(원)") is None and u.unmarked_share_price("행사가격", "1차", 5000, 1000) is False


XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>전환사채 내역 (단위 : 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>제8회 전환사채</TD><TD>제9회 전환사채</TD></TR>
<TR><TD>액면금액</TD><TD>10,000,000</TD><TD>5,000,000</TD></TR>
<TR><TD>전환가액</TD><TD>2,932 / 주</TD><TD>3,872</TD></TR>
</TABLE>
</SECTION-2></SECTION-1>
</BODY></DOCUMENT>
"""


def test_price_with_a_tail_is_read_like_a_plain_one(tmp_path):
    path = tmp_path / "20250728000408.xml"
    path.write_text(XML, encoding="utf-8")
    rows = {(r.label_raw, r.col_index): r for r in extract_report_lines(
        path, rcept_no="20250728000408", corp_code="00000000", report_fiscal_year=2025,
        report_fiscal_period="H1", include_notes=True) if r.statement == "note"}
    assert rows[("액면금액", 0)].value_won == 10_000_000_000
    assert (rows[("전환가액", 0)].value_won, rows[("전환가액", 0)].value_raw) == (2932, "2,932 / 주")
    assert rows[("전환가액", 1)].value_won == 3872
