"""R428 - a column path segment that is only a number and '%' is a rate row folded into the header
('채무불이행율 | 2.2% | 49.7%' above the 총 장부금액 / 손실충당금 rows, 이엠앤아이 20210324000850 table 11), not a unit mark:
the 천원 amounts below must not be stored as non-monetary (value_won NULL)."""
from __future__ import annotations

import pytest

from fin2.extract.units import column_is_non_money as f


@pytest.mark.parametrize("label", [
    "(단위: 천원)>3개월 이내 정상>당기말 매출채권>2.2%",
    "(단위: 원)>정상채권>당기 3분기말>0.43%",
    "(단위: 천원)>당분기>2.74%>자본화된 차입원가",
    "(단위: 천원)>롯데지에스화학㈜>49.00%",
    "(단위: 천원)>10%상승",
])
def test_bare_percentage_segment_is_no_unit_mark(label):
    assert f(label) is False


@pytest.mark.parametrize("label", [
    "2.2%", "(단위: 천원)>이자율(%)", "지분율>50%", "(단위: 천원)>비율>10%", "(단위: 천원)>당기>이자율",
])
def test_real_ratio_columns_stay_non_money(label):
    assert f(label) is True
