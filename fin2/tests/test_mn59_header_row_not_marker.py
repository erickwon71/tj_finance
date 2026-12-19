"""mn59 - a header row led by a period word ('전기 | 당기 | 해외사업환산차익') is no prior-row block marker."""
from fin2.verification import machine_note as mn

HEADER_LED_BY_PERIOD = [
    ["(단위: 천원)", "(단위: 천원)", "(단위: 천원)", "(단위: 천원)", "(단위: 천원)"],
    ["구  분", "미반영손실", "미반영손실", "미반영손실", "미반영손실"],
    ["전기", "당기", "해외사업환산차익", "누  적"],
    ["주식회사 위시빈", "39,295", "31,229", "-", "70,524"],
]


def test_header_row_is_not_a_marker():
    assert mn._prior_block_rows(HEADER_LED_BY_PERIOD) == set()


def test_switch_off_keeps_old_reading(monkeypatch):
    monkeypatch.setattr(mn, "_MN59_HEADER_ROW_NOT_MARKER", False)
    assert mn._prior_block_rows(HEADER_LED_BY_PERIOD) == {2, 3}


def test_real_marker_rows_still_open_a_block():
    grid = [["구분", "금액"], ["당기말", "1,000"], ["전기말", ""], ["현금", "2,500"], ["당기말", ""], ["현금", "3,100"]]
    assert mn._prior_block_rows(grid) == {2, 3}


def test_marker_row_with_amounts_still_opens_a_block():
    grid = [["구분", "금액"], ["전기말", "5,000"], ["현금", "2,500"]]
    assert mn._prior_block_rows(grid) == {1, 2}
