"""R450: bank-holding revenue - dividends in separate statements, the 순이자수익 marker, 메리츠 total not used, KB separate unknown."""
import pytest

from fin2.layer3 import industry_profiles as ip

HOLD, BANK, MERITZ, KB = "64992", "64121", "00860332", "00688996"


def _l(**kv):
    return [{"label_raw": k, "value_won": v} for k, v in kv.items()]


SEP = _l(순이자손익=-2464, 이자수익=893, 수수료수익=710, 배당수익=26241, 영업이익=23643)


def test_separate_holding_adds_dividend():
    name, rev, comp = ip.apply_revenue_profile(SEP, HOLD, "00382199", "separate")
    assert (name, rev, comp["dividend_revenue"]) == ("bank", 893 + 710 + 26241, 26241)


@pytest.mark.parametrize("induty,basis", [(HOLD, "consolidated"), (BANK, "separate"), (HOLD, None)])
def test_dividend_is_not_added_elsewhere(induty, basis):
    assert ip.apply_revenue_profile(SEP, induty, "00382199", basis)[1] == 893 + 710


def test_net_interest_revenue_marker():
    lines = [{"label_raw": "(1) 순이자수익", "value_won": 9770}, {"label_raw": "1. 이자수익", "value_won": 16036},
             {"label_raw": "1. 수수료수익", "value_won": 1043}]
    assert ip.apply_revenue_profile(lines, HOLD, "00980122", "consolidated")[1] == 17079


def test_net_interest_loss_marker():
    lines = _l(순이자손실=-74, 이자수익=99, 배당금수익=781)
    assert ip.apply_revenue_profile(lines, HOLD, "00878915", "separate")[1] == 880


def test_gate_b_confirms_the_dividend_component():
    from types import SimpleNamespace as NS

    from fin2.audit.face_audit import _recompute_profile_revenue
    face = [NS(amount_won=v, statement="IS", basis="separate") for v in (893, 710, 26241)]
    il = {"profile": "bank", "interest_revenue": 893, "fee_revenue": 710, "dividend_revenue": 26241}
    assert _recompute_profile_revenue(il, {}, face, "separate")[0] == 27844
    assert _recompute_profile_revenue({**il, "dividend_revenue": 5}, {}, face, "separate") is None


def test_general_holding_is_untouched():
    assert ip.apply_revenue_profile(_l(배당수익=100, 이자수익=5), HOLD, "00120562", "separate") is None


def test_meritz_consolidated_total_is_not_used():
    lines = _l(영업수익=465745, 보험영업수익=87316, 이자수익=40217, 수수료수익=5981, 기타영업수익=24411)
    assert ip.apply_revenue_profile(lines, HOLD, MERITZ, "consolidated")[1] == 133514   # without 기타영업수익
    assert ip.apply_revenue_profile(lines, HOLD, MERITZ, "separate") is None       # the filed total stays
    assert ip.apply_revenue_profile(lines, HOLD, "00382199", "consolidated") is None


def test_unknown_revenue():
    assert ip.revenue_is_unknown(KB, "separate") and not ip.revenue_is_unknown(KB, "consolidated")
    assert ip.revenue_is_unknown("00432102", "consolidated")


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ip, "_R450_HOLDING_REVENUE", False)
    assert ip.apply_revenue_profile(SEP, HOLD, "00382199", "separate")[1] == 893 + 710
    assert not ip.revenue_is_unknown(KB, "separate")
