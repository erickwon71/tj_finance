"""mn94: a qualified period label with a printed dash ('전기말(반영전) | -') is a zero balance row, not a prior banner."""
from fin2.verification import machine_note as mn

_HEADER = ["항목", "반영효과"]
_ROWS = [["평가손익", "(14,397)"], ["법인세효과", "3,959"], ["당기초(반영후)", "(10,438)"]]


def test_dash_row_opens_no_prior_block():
    grid = [_HEADER, ["전기말(기업회계기준서 제1109호 반영전)", "-"], *_ROWS]
    assert not mn._prior_block_rows(grid) & {2, 3, 4}


def test_amount_free_qualified_row_still_opens_the_block():
    grid = [_HEADER, ["전기말(재작성된 금액):", ""], *_ROWS[:2]]
    assert {1, 2, 3} <= mn._prior_block_rows(grid)
