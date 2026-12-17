"""mn53 - a block marker row may carry a parenthesised qualifier ('전기말(재작성된 금액):', 풀무원 20200330004464 table 18):
the loader reads the short amount-free row as a prior-period banner, so the machine must drop the block's amounts too."""
from __future__ import annotations

from fin2.verification import machine_note as mn


def _grid(marker):
    return [["구분", "1년 미만", "합계"], ["당기말:", "", ""], ["차입금", "1,000", "2,000"],
            [marker, "", ""], ["차입금", "3,000", "4,000"]]


def test_qualified_prior_marker_opens_the_prior_block():
    assert mn._prior_block_rows(_grid("전기말(재작성된 금액):")) == {3, 4}
    assert mn._prior_block_rows(_grid("전기말 (재작성)")) == {3, 4}


def test_marker_with_amounts_or_other_words_is_no_marker():
    assert mn._prior_block_rows(_grid("전기말 잔액")) == set()
    g = _grid("전기말(재작성)")
    g[3] = ["전기말(재작성)", "5,000", ""]
    assert mn._prior_block_rows(g) == set()
