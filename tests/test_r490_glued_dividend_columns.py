"""R490 (유안타증권 20200515001789 consolidated table 30): a '전분기배당금' column is a prior-period column."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("label", [
    "전분기배당금", "전반기배당금", "전기배당금", "전기배당금수익", "전분기총포괄이익(손실)", "(단위: 원)>전분기배당금",
])
def test_glued_word_names_a_prior_column(label):
    assert ns.period_rank(label) == 1


@pytest.mark.parametrize("label", [
    "당분기 배당금",
    "당기배당금수익",
    # the CURRENT stock option cost in 20241114002259 (accumulated + this + remaining = total)
    "(단위: 원)>전분기인식보상원가",
    "전기요금",            # electricity
])
def test_other_columns_are_not_prior(label):
    assert ns.period_rank(label) != 1


@pytest.mark.parametrize("row", ["전기배당금", "전분기배당금"])
def test_a_dividend_row_label_is_no_period_banner(row):
    assert ns.body_period_banner(row, ()) is None


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R490_GLUED_COLUMN_WORDS", False)
    assert ns.period_rank("전분기배당금") is None
