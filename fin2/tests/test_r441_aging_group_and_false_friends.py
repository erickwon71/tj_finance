"""R441 (2026-12-23): an aging-group header ('연체된 일수>12개월 초과') and words that only contain '일수'/'적수' by chance
('모바일수익', '누적수익') no longer make a column non-monetary; real day / weighted-day columns still do."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.extract.units as u  # noqa: E402


@pytest.mark.parametrize("label", [
    "(단위: 천원)>연체된 일수>12개월 초과 (연체)>당반기말 매출채권",
    "연체된 일수>계", "연체(경과)된 일수>합계", "연령일수>1~30일", "발생일기준일수>합계", "경과일수>30일미만",
    "채권발생경과일수>합계", "매출채권연체일수>미연체",
    "모바일수익>당기", "2018년01월01일수정후>금액", "누적수익", "누적수익>당기", "누적수입", "누적수령액",
])
def test_amount_columns(label):
    assert u.column_is_non_money(label) is False


@pytest.mark.parametrize("label", [
    "평균 연체일수", "연체일수", "일수>당기", "가중평균일수>당기", "해당일수", "일수(일)", "적수>당기", "유통주식적수",
    "주식수*일수", "누적수량", "연체일수>평균연체일수",
])
def test_day_and_share_columns_stay_non_money(label):
    assert u.column_is_non_money(label) is True


def test_switch_off_restores_old_reading(monkeypatch):
    monkeypatch.setattr(u, "_R441_AGING_GROUP_AND_FALSE_FRIENDS", False)
    assert u.column_is_non_money("연체된 일수>계") is True
    assert u.column_is_non_money("누적수익") is True
