"""R474 - a dividend line of a disposition statement ('전기 : -원 ( -%)', '전기 : 200(40%)') is no prior-period banner:
the current-period rows below it ('차기이월미처분이익잉여금') stay loaded."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("label", [
    "전기 : -원 ( -%)",
    "전기    -원(%)",
    "전기 - 원( - %)",
    "전기: -",
    "전기 : 200(40%)",
    "       전기 : -원(0%)",
])
def test_dividend_line_is_no_prior_banner(label):
    assert ns.body_period_banner(label, ["", ""]) is None


@pytest.mark.parametrize("label", ["전기", "전기말:", "전기초:", "전분기", "<전기>", "전기말 (감사받지 아니한 재무제표)"])
def test_prior_banners_are_still_read(label):
    assert ns.body_period_banner(label, ["", ""]) == 1


@pytest.mark.parametrize("label", ["당기", "당기말", "당분기:"])
def test_current_banners_are_untouched(label):
    assert ns.body_period_banner(label, []) == 0


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R474_DIVIDEND_LINE_IS_NO_PRIOR_BANNER", False)
    assert ns.body_period_banner("전기: -", []) == 1
