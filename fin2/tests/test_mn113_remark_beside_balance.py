"""mn113 - a '전기말' row with a '비고' remark, or the balance word repeated beside it, still closes the '전기초' block."""
from __future__ import annotations

import fin2.verification.machine_note as mn

# 20211115002419 table 70 (휴럼)
REMARK = [
    ["구 분", "일자", "주식수", "자본금", "비고"],
    ["전기초", "2020-01-01", "22,420,747", "2,242,074,700", "-"],
    ["전환권행사", "2020-07-15", "951,774", "95,177,400", "총 4건"],
    ["전기말", "2020-12-31", "23,372,521", "2,337,252,100", "자기주식 40주는 신주배정 제외"],
    ["합병으로 인한 변동", "2021-07-15", "4,310,000", "431,000,000", "-"],
    ["당분기말", "2021-09-30", "36,440,420", "3,644,042,000", "-"],
]
# 20180402000639 table 28 (피엔에이치테크)
REPEATED = [
    ["구 분", "내역", "주식수", "자본금"],
    ["전기초", "", "264,096", "1,000,000"],
    ["2016-04-19", "유상증자", "204,040", "102,020"],
    ["전기말", "전기말", "3,025,060", "1,512,530"],
    ["2017-06-06", "유상증자", "120,000", "60,000"],
    ["당기말", "당기말", "3,469,060", "1,734,530"],
]


def test_remark_in_the_remark_column_is_no_item_label():
    # the '전기초' block ends at '전기말'; the movements below it are current
    assert mn._prior_block_rows(REMARK) == {1, 2, 3}


def test_repeated_balance_word_is_no_item_label():
    assert mn._prior_block_rows(REPEATED) == {1, 2, 3}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN113_REMARK_BESIDE_BALANCE", False)
    assert mn._prior_block_rows(REMARK) == {3, 4}
    assert mn._prior_block_rows(REPEATED) == {3, 4}


def test_a_row_with_an_item_label_of_its_own_is_still_no_balance_row():
    grid = [["구 분", "내역", "금액"], ["전기말", "대손충당금", "100"]]
    assert mn._balance_seq(grid) == []
