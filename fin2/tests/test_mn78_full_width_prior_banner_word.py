"""mn78 - a full-width '전기초' banner followed by a '당기초' / '당기 변동액' block is no header level of every column."""
from __future__ import annotations

import pytest

import fin2.verification.machine_note as mn

HEAD = ["구분", "토지", "건물"]


def _grid(prior="전기초", current="당기초"):
    return [HEAD, [prior] * 3, ["기초", "1,111,000", "1,112,000"], [current, "", ""], ["기초", "2,221,000", "2,222,000"]]


@pytest.mark.parametrize("prior,current", [("전기초", "당기초"), ("전기초:", "당기 변동액"), ("전분기초", "당분기초"),
                                           ("전기초", "전기말/당기초:"), ("전기말(*)", "당분기말")])
def test_the_prior_banner_makes_no_column_prior(prior, current):
    assert mn._prior_columns(_grid(prior, current)) == set()


def test_without_a_current_block_the_whole_table_stays_prior():
    assert mn._prior_columns(_grid()[:3]) == {0, 1, 2}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN78_BANNER_WORDS", False)
    assert mn._prior_columns(_grid()) == {0, 1, 2}
