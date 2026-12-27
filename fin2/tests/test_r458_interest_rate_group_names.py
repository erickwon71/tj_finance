"""R458 (2026-12-27): '이자율' inside the name of an amount group ('고정이자율', '이자율 관련', '유효이자율법에 따른 이자수익') does not make
the column non-monetary; rate columns and rate cells inside such a column still have no value_won."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.extract.units as u  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402


@pytest.mark.parametrize("label", [
    "(단위: 백만원)>제 47(당) 기>[고정이자율]", "(단위 : 원)>당분기말>고정이자율", "당기말>변동이자율:", "당기말><고정이자율>",
    "당반기말>고정이자율(*1)", "당분기>변동이자율 금융상품", "당분기말>금융자산(고정이자율):", "고 정 이 자 율",
    "당분기말>미결제약정금액>이자율 관련", "(단위: 천원)>이자율위험", "당분기말>이자율 상승시", "당 기>이자율 1% 상승",
    "(단위: 천원)>이자율스왑", "(단위: 원)>당 기>금융수익-유효이자율법에 따른 이자수익", "비현금 변동>유효이자율상각",
    "(단위: 백만원)>유효이자율조정금액", "합계 구간>1년 이내>이자율 유형 합계",
])
def test_amount_group_names(label):
    assert u.column_is_non_money(label) is False
    assert u.column_is_interest_rate_group(label) is True


@pytest.mark.parametrize("label", [
    "이자율", "당기말>이자율(%)", "연이자율", "유효이자율", "고정이자율(%)", "변동이자율(연%)>이자율", "가중평균이자율", "무위험이자율",
    "이자율스왑>이자율(%)", "고정이자율>지분율(%)", "이자율 1%", "고정이자율>USD",
    "무위험이자율은 부여일의 예상수명에 해당하는 국고채 시장이자율 위험을 기초로 현물이자율을 산출하였습니다.",
])
def test_rate_columns_stay_non_money(label):
    assert u.column_is_non_money(label) is True
    assert u.column_is_interest_rate_group(label) is False


def test_ordinary_amount_column_is_no_rate_group():
    assert u.column_is_interest_rate_group("당기말>장부금액") is False
    assert u.column_is_interest_rate_group(None) is False


@pytest.mark.parametrize("row,raw,stays", [
    ("차입금, 이자율", "0.0372", True), ("금융자산", "3.5%", True), ("차입금, 이자율", "5", True), ("계약금액 [USD, 천]", "1,000", True),
    ("미결제약정 수량", "2,300", True), ("금융자산", "6,250,418", False), ("금융부채", "(17,258,183)", False),
    ("이자율스왑", "967", False), ("합 계", "0", False),
])
def test_cells_of_a_rate_group_column(row, raw, stays):
    assert u.cell_stays_non_money(row, raw) is stays


def test_switch_off_restores_old_reading(monkeypatch):
    monkeypatch.setattr(u, "_R458_INTEREST_RATE_GROUP_NAMES", False)
    assert u.column_is_non_money("당기말>고정이자율") is True
    assert u.column_is_interest_rate_group("당기말>고정이자율") is False


_DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE ATOC="Y">III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE ATOC="Y">3. 연결재무제표 주석</TITLE>
<P>5. 이자율위험</P>
<TABLE><TBODY><TR><TD>(단위: 백만원)</TD></TR></TBODY></TABLE>
<TABLE><THEAD><TR><TH>구 분</TH><TH>고정이자율</TH><TH>이자율(%)</TH></TR></THEAD>
<TBODY>
<TR><TD>금융자산</TD><TD>6,250,418</TD><TD>3.10</TD></TR>
<TR><TD>금융부채</TD><TD>(17,258,183)</TD><TD>4.20</TD></TR>
<TR><TD>평균이자율</TD><TD>3.125</TD><TD>4.20</TD></TR>
</TBODY></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def test_extraction(tmp_path):
    p = tmp_path / "20990101000001.xml"
    p.write_text(_DOC, encoding="utf-8")
    rows = [l for l in extract_report_lines(p, rcept_no="20990101000001", corp_code="00000000", report_fiscal_year=2024,
                                            report_fiscal_period="FY", include_notes=True) if l.statement == "note"]
    got = {(l.label_raw, l.col_label.split(">")[-1]): (l.value_won, l.value_raw) for l in rows}
    assert got[("금융자산", "고정이자율")] == (6_250_418_000_000, None)
    assert got[("금융부채", "고정이자율")] == (-17_258_183_000_000, None)
    assert all(v[0] is None for k, v in got.items() if k[0] == "평균이자율" or k[1] == "이자율(%)")
