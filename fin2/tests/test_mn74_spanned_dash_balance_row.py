"""mn74 - a colspan balance row with only a dash ('전기말 ... | -') is a data row, not a period banner in the column header."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402

HEAD = [
    ["구  분", "12개월 기대신용손실", "전체기간 기대신용손실", "전체기간 기대신용손실", "합계"],
    ["구  분", "12개월 기대신용손실", "손상 미인식", "손상 인식", "합계"],
]
ROWS = HEAD + [
    ["전기말", "전기말", "전기말", "전기말", "-"],
    ["회계정책의 변경(*)", "회계정책의 변경(*)", "회계정책의 변경(*)", "회계정책의 변경(*)", "1,748"],
    ["기초", "1,722", "26", "-", "1,748"],
]


def test_balance_row_does_not_name_the_columns_prior():
    assert mn._prior_columns(ROWS) == set()


def test_spanned_period_banner_stays_a_header_row():
    grid = [["구분", "구분", "구분"], ["당기말", "당기말", "전기말"], ["매출채권", "1,000,000", "2,000,000"]]
    assert mn._prior_columns(grid) == {2}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN74_SPANNED_DASH_BALANCE_ROW", False)
    assert mn._prior_columns(ROWS) == {0, 1, 2, 3}
