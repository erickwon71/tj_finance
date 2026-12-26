"""mn69: a left-out DB cell answers a missing amount it prints with a space before the comma, or that it starts with."""
from types import SimpleNamespace as NS

import pytest

from fin2.verification import machine_note as mn


def _skipped(*cells):
    rows = [NS(value_won=None, adecimal=None, value_raw=v, label_raw=lab) for lab, v in cells]
    return [(mn._label_parts(r.label_raw), mn._skipped_amounts(r), mn._leading_amount(r)) for r in rows]


def test_space_before_comma():
    assert mn._take_skipped(_skipped(("국민은행", "160 ,130 (EUR 122,800)")), 160130, "다른 행")


def test_small_leading_amount_with_another_label_is_used_once():
    sk = _skipped(("통화옵션(TRF)", "1,093원(USD당 누적이익100원 도달시 해지)"))
    assert mn._take_skipped(sk, 1093, "월만기일시장환율>=1,093원")
    assert not mn._take_skipped(sk, 1093, "월만기일시장환율>=1,093원")


def test_ambiguous_or_not_leading_stays_a_finding():
    assert not mn._take_skipped(_skipped(("가", "1,093원(조건 A)"), ("나", "1,093원(조건 B)")), 1093, "다")
    assert not mn._take_skipped(_skipped(("가", "기준 1,093원(조건)")), 1093, "다")


@pytest.mark.parametrize("raw", ["1,093", "(1,093)", "1,093 2,000", None])
def test_plain_amounts_have_no_leading_amount(raw):
    assert mn._leading_amount(NS(value_won=None, value_raw=raw)) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN69_LEADING_AMOUNT", False)
    assert not mn._take_skipped(_skipped(("통화옵션", "1,093원(조건)")), 1093, "다른 행")
