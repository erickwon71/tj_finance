"""R480 - a current-period marker row that prints only dashes ends the prior banner above it
(JYP Ent. 20190814000760 consolidated table 50)."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("label, cells", [
    ("당반기", ["-", "-", "-"]),
    ("당 반 기 :", ["－", "", "-"]),
    ("당기", ["-"]),
])
def test_dash_only_current_marker_is_read(label, cells):
    assert ns.dash_current_marker(label, cells) == label.replace(" ", "").rstrip(":")


@pytest.mark.parametrize("label, cells", [
    ("당반기", ["-", "(18,488)"]),          # a data row
    ("당반기", ["", ""]),                   # amount-free: the R417 banner path reads it
    ("전기", ["-", "-"]),                   # prior marker: not changed
    ("당기손익", ["-", "-"]),               # an item name
    ("소계", ["-"]),
])
def test_other_rows_are_not_read(label, cells):
    assert ns.dash_current_marker(label, cells) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R480_DASH_CURRENT_MARKER_ENDS_BANNER", False)
    assert ns.dash_current_marker("당반기", ["-"]) is None


def test_prior_banner_ends_at_dash_marker():
    # the word becomes the banner in force, so the rows below are no longer labelled as prior
    banner = ns.banner_after_bracketed_current("당반기", "전기", ["2012-06-01", "2013-06-21"])
    assert ns.period_rank(banner) == 0
