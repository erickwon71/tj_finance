"""mn72 (R455) - one '<전기>' cell over the full width under the column header opens a row block, it is no header level of every column."""
from __future__ import annotations

import pytest

import fin2.verification.machine_note as mn

HEAD = ["구분", "토지", "건물"]


def _grid(prior="<전기>", current="<당기>"):
    return [HEAD, [prior] * 3, ["기초", "1,111,000", "1,112,000"], [current] * 3, ["기초", "2,221,000", "2,222,000"]]


@pytest.mark.parametrize("prior,current", [("<전기>", "<당기>"), ("< 전 기 >", "< 당 기 >"), ("(전기)", "(당기)"), ("[전기말]:", "[당기말]:"), ("전기", "당기")])
def test_full_width_banner_makes_no_column_prior(prior, current):
    assert mn._prior_columns(_grid(prior, current)) == set()


def test_without_a_current_block_the_whole_table_stays_prior():
    assert mn._prior_columns(_grid()[:3]) == {0, 1, 2}


def test_two_period_header_still_drops_its_prior_columns():
    grid = [["구분", "당기말", "당기말", "전기말"], ["", "토지", "건물", "토지"], ["기초", "1,111,000", "1,112,000", "1,113,000"]]
    assert mn._prior_columns(grid) == {3}


def test_a_cell_with_only_a_line_break_is_blank(monkeypatch):
    # 20170515004025 consolidated table 145
    grid = [HEAD, ["<전기>", "&cr;", "&cr;"], ["기초", "1,111,000", "1,112,000"], ["<당분기>", "", "&cr;"], ["기초", "2,221,000", "2,222,000"]]
    assert mn._prior_block_rows(grid) == {1, 2}
    monkeypatch.setattr(mn, "_MN72_BREAK_ONLY_CELL_IS_BLANK", False)
    assert mn._prior_block_rows(grid) == set()


def test_end_row_misprinted_as_current_stays_in_the_bracketed_prior_block(monkeypatch):
    # 20260319001104 separate table 51 (20221110000069 consolidated table 162 prints '당기초' as well)
    grid = [HEAD, ["<전기>", "", ""], ["기초", "1,111,000", "1,112,000"], ["당기말", "2,221,000", "2,222,000"],
            ["<당기>", "", ""], ["당기초", "2,221,000", "2,222,000"], ["당분기말", "3,331,000", "3,332,000"]]
    assert mn._prior_block_rows(grid) == {1, 2, 3}
    # no '<당기>' below: '당기말' closes the block as before
    assert mn._prior_block_rows(grid[:4] + [["취득", "3,331,000", "3,332,000"]]) == {1, 2}
    monkeypatch.setattr(mn, "_MN72_BRACKETED_SPAN", False)
    assert mn._prior_block_rows(grid) == {1, 2}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN72_FULL_WIDTH_PRIOR_BANNER", False)
    assert mn._prior_columns(_grid()) == {0, 1, 2}
