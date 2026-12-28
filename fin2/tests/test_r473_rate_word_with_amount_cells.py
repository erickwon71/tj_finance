"""R473 (2026-12-28): a column whose only non-money mark is '이자율' is an amount column when its cells print comma-grouped amounts
and no rate; columns with another mark, rate cells or an unrelated sentence stay non-monetary."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.extract.units as u  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402

SENTENCE = "당기말 현재 다른 모든 변수가 일정하고 이자율이 1% 변동시 연결기업의 법인세비용차감전순손익에 미치는 영향은 다음과 같습니다"
FX_SENTENCE = ("시장이자율이 변동한다면, 손익은 증가 또는 감소하였을 것입니다. 이 분석은 환율과 같은 다른 변수는 변동하지 않는다고 "
               "가정하였으며, 구체적인 손익의 변동금액은 다음과 같습니다.")


@pytest.mark.parametrize("label", [
    "(단위:백만원)>당분기말>자산>매매목적>이자율", "자산>매매목적>이자율:", "대체지표 이자율로의 전환대상>부채",
    "(단위: 천원)>당분기말>고정이자율부 금융상품", "위험>시장위험>이자율위험>이자율이 1% 변동할 경우 손익에 미치는 영향",
    "위험>이자율위험>" + SENTENCE, FX_SENTENCE, "(단위:백만원)>당분기말>이자율(%)>사채액면금액",
])
def test_rate_word_is_the_only_mark(label):
    assert u.column_is_non_money(label) is True
    assert u.column_mark_is_rate_word_only(label) is True


@pytest.mark.parametrize("label", [
    "당기말>이자율(%)", "이자율(%)>당분기말", "당기말>USD>이자율", "이자율위험>할인율, 측정 투입변수", "이자율>수량", "당기말>외화>이자율",
    "USD>" + SENTENCE, "당기말>장부금액", "당기말>고정이자율", None,
    "또한, 무위험이자율은 부여일의 예상수명에 해당하는 국고채 시장이자율을 기초로 현물이자율을 산출하였습니다. 기대주가는 과거 자료입니다",
])
def test_other_columns_are_not_affected(label):
    assert u.column_mark_is_rate_word_only(label) is False


@pytest.mark.parametrize("raws,amounts", [
    (["20,354,284", "-", "967"], True), (["(1,354,447)", ""], True), (["3.5", "2,000"], False), (["3.5%", "2,000"], False),
    (["5", "4"], False), ([], False), (["-", None], False),
])
def test_cells_print_amounts(raws, amounts):
    assert u.cells_print_amounts(raws) is amounts


_DOC = f"""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE ATOC="Y">III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE ATOC="Y">3. 연결재무제표 주석</TITLE>
<P>5. 파생상품</P>
<TABLE><TBODY><TR><TD>(단위: 백만원)</TD></TR></TBODY></TABLE>
<TABLE><THEAD><TR><TH>구 분</TH><TH>이자율</TH><TH>이자율(%)</TH></TR></THEAD>
<TBODY>
<TR><TD>이자율스왑</TD><TD>483,355</TD><TD>3.10</TD></TR>
<TR><TD>주식선도</TD><TD>120</TD><TD>4.20</TD></TR>
<TR><TD>이자율스왑(USD)</TD><TD>10,102</TD><TD>4.20</TD></TR>
</TBODY></TABLE>
<P>6. 차입금</P>
<TABLE><TBODY><TR><TD>(단위: 백만원)</TD></TR></TBODY></TABLE>
<TABLE><THEAD><TR><TH>구 분</TH><TH>이자율</TH><TH>금액</TH></TR></THEAD>
<TBODY>
<TR><TD>운영자금</TD><TD>3.10</TD><TD>5,000</TD></TR>
<TR><TD>시설자금</TD><TD>4,250</TD><TD>6,000</TD></TR>
</TBODY></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "20990101000001.xml"
    p.write_text(_DOC, encoding="utf-8")
    rows = [l for l in extract_report_lines(p, rcept_no="20990101000001", corp_code="00000000", report_fiscal_year=2024,
                                            report_fiscal_period="FY", include_notes=True) if l.statement == "note"]
    return {(l.label_raw, l.col_label.split(">")[-1]): (l.value_won, l.value_raw, l.unit_source) for l in rows}


def test_extraction(tmp_path):
    got = _rows(tmp_path)
    assert got[("이자율스왑", "이자율")] == (483_355_000_000, None, "declared")
    assert got[("주식선도", "이자율")] == (120_000_000, None, "declared")
    assert got[("이자율스왑(USD)", "이자율")] == (None, "10,102", "non_monetary")
    assert all(v[0] is None for k, v in got.items() if k[1] == "이자율(%)")
    assert got[("시설자금", "이자율")] == (None, "4,250", "non_monetary")       # a rate column: 3.10 stands beside it
    assert got[("시설자금", "금액")][0] == 6_000_000_000


def test_switch_off_restores_old_reading(monkeypatch, tmp_path):
    monkeypatch.setattr(u, "_R473_RATE_WORD_WITH_AMOUNT_CELLS", False)
    assert _rows(tmp_path)[("이자율스왑", "이자율")] == (None, "483,355", "non_monetary")
