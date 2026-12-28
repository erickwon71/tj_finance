"""R475 - a '당기손익' sub-heading inside a prior-period block is no current-period banner."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("label", [
    "당기손익", "당기 손익", "당기손익:", "당기순손익", "당기순이익", "당기손익(*1)", "당3분기손익", "당기총포괄손익",
])
def test_item_heading_is_no_current_banner(label):
    assert ns.body_period_banner(label, ["", ""]) is None


@pytest.mark.parametrize("label, rank", [
    ("당기", 0), ("당기말", 0), ("당기 변동액", 0), ("당반기:", 0),
    ("전기", 1), ("전기손익", 1), ("<제 78(전) 기 반기>", 1),
])
def test_period_banners_are_unchanged(label, rank):
    assert ns.body_period_banner(label, ["", ""]) == rank


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R475_ITEM_HEADING_IS_NO_CURRENT_BANNER", False)
    assert ns.body_period_banner("당기손익", []) == 0
