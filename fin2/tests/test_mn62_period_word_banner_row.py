"""mn62 (2026-12-23): a single-cell row that is only a period word ('<전 1분기>') opens a prior block, like the loader's R417 banner."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402

_HEAD = [["(단위: 천원)"], ["구   분", "산업재산권", "회원권", "합계"]]
_CUR = [["<당 1분기>"], ["취득원가:"], ["기초금액", "802,692", "13,286", "815,978"]]


def _grid(prior_marker, *, extra=None):
    prior = [[prior_marker], ["취득원가:"], ["기초금액", "800,904", "24,419", "825,323"]]
    return _HEAD + _CUR + (extra or []) + prior


@pytest.mark.parametrize("marker", ["<전 1분기>", "<전 3분기>", "전 1분기>", "<\n전 반기\n>", "전3분기"])
def test_period_word_row_opens_prior_block(marker):
    g = _grid(marker)
    rows = mn._prior_block_rows(g)
    assert rows == {5, 6, 7}


@pytest.mark.parametrize("label", ["전기손익인식금융자산", "당기손익", "전기초 장부금액"])
def test_text_label_is_not_a_banner(label):
    assert mn._prior_block_rows(_grid(label)) == set()


def test_header_row_with_other_words_is_not_a_banner():
    g = _HEAD + [["전기초", "자본금", "이익잉여금", "합계"], ["기초", "1,000", "2,000", "3,000"]]
    assert mn._prior_block_rows(g) == set()


def test_current_period_word_closes_prior_block():
    g = _HEAD + [["<전 1분기>"], ["기초금액", "1", "2", "3"], ["<당 1분기>"], ["기초금액", "4", "5", "6"]]
    assert mn._prior_block_rows(g) == {2, 3}
