"""mn112 - a '<전기>' block printed last runs to the end of the table, its misprinted '당기말' end row included."""
from __future__ import annotations

import fin2.verification.machine_note as mn

# 20260515000044 separate table 84
GRID = [
    ["구분", "자본금", "기타자본잉여금"],
    ["<당분기>", "<당분기>", "<당분기>"],
    ["기초", "5,003,050,000", "2,008,524,462"],
    ["당기말", "5,003,050,000", "2,025,032,462"],
    ["<전기>", "<전기>", "<전기>"],
    ["기초", "4,865,686,500", "2,000,270,462"],
    ["당기말", "5,003,050,000", "2,008,524,462"],
]


def test_misprinted_end_row_of_the_last_prior_block_is_prior():
    assert mn._prior_block_rows(GRID) == {4, 5, 6}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN112_PRIOR_SPAN_TO_TABLE_END", False)
    assert mn._prior_block_rows(GRID) == {4, 5}


def test_no_current_block_above_keeps_the_table_as_before(monkeypatch):
    grid = GRID[:1] + GRID[4:]
    on = mn._prior_block_rows(grid)
    monkeypatch.setattr(mn, "_MN112_PRIOR_SPAN_TO_TABLE_END", False)
    assert on == mn._prior_block_rows(grid)


def test_a_current_row_below_without_brackets_opens_the_current_block():
    grid = GRID + [["당분기", "", ""], ["기초", "1,111,000", "1,112,000"]]
    assert mn._prior_block_rows(grid) == {4, 5}
