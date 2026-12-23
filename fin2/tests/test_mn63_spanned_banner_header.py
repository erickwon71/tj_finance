"""mn63 (2026-12-23): a colspan-copied period banner row ('당기말 x4 | 전기말 x3') is a header row, so the 전기말 columns are dropped (R411)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402

_GRID = [
    ["(단위:천원)"] * 7,
    ["당기말"] * 4 + ["전기말"] * 3,
    ["구분", "취득원가", "상각누계액", "장부금액", "취득원가", "상각누계액", "장부금액"],
    ["토지", "3,129,318", "-", "3,129,318", "2,812,861", "-", "2,812,861"],
    ["건물", "6,420,385", "(730,458)", "5,689,927", "6,110,948", "(576,742)", "5,534,206"],
]


def test_spanned_banner_keeps_header_and_drops_prior_columns():
    assert mn._prior_columns(_GRID) == {4, 5, 6}


def test_marker_row_with_own_cells_is_still_a_data_row():
    grid = [["(단위:천원)", "", ""], ["구분", "기초", "기말"], ["전기말", "100,000", "200,000"], ["당기말", "300,000", "400,000"]]
    assert mn._prior_columns(grid) == set()


def test_period_end_word_with_item_name_alone_opens_prior_block():
    head = [["(단위:천원)"], ["구분", "3개월 이내", "계"]]
    g = head + [["당반기말 매출채권", "", ""], ["총장부금액", "7,943,679", "9,222,943"],
                ["전기말 \n매출채권", "", ""], ["총장부금액", "9,161,638", "10,357,600"]]
    assert mn._prior_block_rows([[c.replace("\n", "") for c in r] for r in g]) == {4, 5}


def test_row_with_amounts_led_by_period_end_word_is_no_banner():
    g = [["(단위:천원)"], ["구분", "금액"], ["당기말 잔액", "100"], ["전기말 잔액", "200"]]
    assert mn._prior_block_rows(g) == set()


def test_typo_period_word_banner_opens_prior_block():
    head = [["(단위:천원)"], ["구분", "정상", "합계"]]
    g = head + [["당기말", "", ""], ["총 장부금액", "65,546,426", "65,774,033"], ["전기초말", "", ""], ["총 장부금액", "61,679,263", "62,104,332"]]
    assert mn._prior_block_rows(g) == {4, 5}


def test_stacked_input_cell_is_no_amount():
    assert mn._read_source_cell("1,685원&cr;36.9%&cr;0.49%~1.11%&cr;10.81%~18.17%") is None
    assert mn._read_source_cell("1,685원") == 1685


def test_share_count_label_with_footnote_tail_is_compared():
    assert mn._per_share_label_skipped("기본주당이익 계산을 위한 가중평균유통보통주식수(주1)") is False
    assert mn._per_share_label_skipped("기본주당이익") is True


def test_db_raw_bracketed_negative_on_three_lines_is_read():
    assert mn._read_db_raw("(\n1,279,264\n)") == -1279264
    assert mn._read_db_raw("1,279,264") == 1279264
