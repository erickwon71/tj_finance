"""mn65 - a row that prints only a period word the loader reads as a banner ('<전년동기>', '<전반기누적>') opens / closes a block."""
import pytest
from fin2.verification import machine_note as mn


def grid_for(first, second):
    return [["구분", "기초", "기말"], [first, "", ""], ["매출채권", "43,030", "43,030"], [second, "", ""], ["매출채권", "28,284", "43,030"]]


@pytest.mark.parametrize("cur,prior", [
    ("<당분기>", "<전년동기>"),
    ("<당반기3개월>", "<전반기3개월>"),
    ("<당반기누적>", "<전반기누적>"),
    ("(당분기누적)", "(전분기누적)"),
])
def test_prior_banner_row_opens_prior_block(cur, prior):
    assert mn._prior_block_rows(grid_for(cur, prior)) == {3, 4}


def test_switch_off_keeps_old_reading(monkeypatch):
    monkeypatch.setattr(mn, "_MN65_LOADER_BANNER_ROW", False)
    assert mn._prior_block_rows(grid_for("<당분기>", "<전년동기>")) == set()


def test_text_line_with_figures_is_no_banner():
    grid = [["구분", "금액"], ["전기 3,300원(66%)", ""], ["배당", "100"]]
    assert mn._prior_block_rows(grid) == set()
