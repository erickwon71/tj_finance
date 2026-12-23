"""mn64 - a period-word header row below amount rows ('전분기 | 기초잔액 | 증가액') opens the prior block; at the top it stays a header (mn59)."""
from fin2.verification import machine_note as mn

REPEATED = [
    ["구분", "기초잔액", "증가액", "분기말잔액"],
    ["공사A", "100", "10", "110"],
    ["합계", "100", "10", "110"],
    ["전분기", "기초잔액", "증가액", "분기말잔액"],
    ["공사B", "1,285,320", "0", "1,285,320"],
]


def test_repeated_header_opens_prior_block():
    assert mn._prior_block_rows(REPEATED) == {3, 4}


def test_switch_off_keeps_mn59_reading(monkeypatch):
    monkeypatch.setattr(mn, "_MN64_REPEATED_HEADER_IS_MARKER", False)
    assert mn._prior_block_rows(REPEATED) == set()


def test_top_header_row_stays_no_marker():
    grid = [["전기", "당기", "해외사업환산차익", "누  적"], ["주식회사 위시빈", "39,295", "31,229", "70,524"]]
    assert mn._prior_block_rows(grid) == set()
