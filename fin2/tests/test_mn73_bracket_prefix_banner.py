"""mn73 (R411) - '(전기말) <item>' alone in its row opens the prior row block, '(당기말) <item>' closes it, as the loader reads them."""
from __future__ import annotations

import pytest

import fin2.verification.machine_note as mn

HEAD = ["구  분", "손상된 채권", "계"]
BLANK = ["", ""]


def _grid(current="(당기말)&cr; 매출채권", prior="(전기말)&cr; 매출채권"):
    return [HEAD, [current] + BLANK, ["기타채권", "1,111,000", "1,112,000"], [prior] + BLANK, ["기타채권", "2,221,000", "2,222,000"]]


@pytest.mark.parametrize("current,prior", [
    ("(당기말)&cr; 매출채권", "(전기말)&cr; 매출채권"),
    ("(당분기말)매출채권및계약자산", "(전기말)매출채권및계약자산"),
])
def test_bracketed_period_word_with_item_name_is_a_block_marker(current, prior):
    assert mn._prior_block_rows(_grid(current, prior)) == {3, 4}


def test_prior_block_first_is_closed_by_the_current_block():
    grid = _grid()
    grid = [grid[0]] + grid[3:] + grid[1:3]
    assert mn._prior_block_rows(grid) == {1, 2}
    # the header test reads the filled grid, where a full-width cell is copied into every column
    filled = [[r[0]] * len(r) if r[0].startswith("(") else r for r in grid]
    assert mn._prior_columns(filled) == set()


def test_a_balance_word_or_an_amount_row_is_no_marker():
    assert mn._bracket_prefix_banner(["(전기말)잔액", "", ""]) is None
    assert mn._bracket_prefix_banner(["(전기말) 매출채권", "1,111,000", ""]) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN73_BRACKET_PREFIX_BANNER", False)
    assert mn._prior_block_rows(_grid()) == set()
