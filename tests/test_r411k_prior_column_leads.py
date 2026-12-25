"""R411-k: an FVTPL category lead ('당기손익금융…') or a cost lead ('당3분기 비용으로 인식>…>전기') must not
make a later prior-period column current."""
import fin2.extract.note_scope as ns
from fin2.extract.note_scope import period_rank


def test_prior_columns_behind_category_or_cost_lead():
    for s in ("당3분기 비용으로 인식>(단위: 천원)>확정급여채무>전기",
              "당기손익 금융부채>전분기말 (검토받지 아니함)>당기손익-공정가치 측정 금융자산",
              "당기손익금융자산처분손실>(단위:원)>전 3분기>3개월"):
        assert period_rank(s) == 1, s


def test_current_columns_stay():
    assert period_rank("당3분기 비용으로 인식>확정급여채무>당3분기") == 0
    assert period_rank("당기손익금융부채>당분기말>x") == 0
    assert period_rank("당분기말>합계>전기말") == 0          # a swallowed body banner, as before
    assert period_rank("당기 비용으로 인식>당기") == 0
    assert period_rank("당기손익금융자산") is None           # no period word at all


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R411K_LEAD", False)
    assert period_rank("당기손익 금융부채>전분기말 (검토받지 아니함)>당기손익-공정가치 측정 금융자산") == 0


def test_category_line_is_no_body_banner():
    # it used to be read as a current banner and prefixed to the columns, turning a prior column current
    assert ns.body_period_banner("당기손익 금융부채", ()) is None
