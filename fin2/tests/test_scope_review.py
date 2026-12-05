"""Pure parts of the scope model reviewer (fin2/verification/scope_review.py): sampling, the
printed-unit rendering of note values, which machine results make a filing a model target.
The claim / pass / issue life cycle needs the verification schema and is exercised by the
live smoke test recorded in docs/plans/verification_note_biz_2014plus_campaign_2026-12-05.md."""
from fin2.verification import scope_review as sr


def test_sample_is_deterministic_and_keeps_order():
    items = list(range(100))
    a = sr.sample(items, 8, "20240101000001")
    assert a == sr.sample(items, 8, "20240101000001")
    assert a == sorted(a) and len(a) == 8
    assert a != sr.sample(items, 8, "20240101000002")
    assert sr.sample(items[:5], 8, "x") == items[:5]


def test_note_value_is_shown_in_the_declared_unit():
    assert sr._printed(4_524_725_202_000, "(단위: 천원)>당 기") == "4,524,725,202천원"
    assert sr._printed(1_500_000, "(단위: 백만원)>당기") == "1,500,000원"   # not a whole number of the unit
    assert sr._printed(12_000_000, "(단위: 백만원)>당기") == "12백만원"
    assert sr._printed(777, "(단위: 원)") == "777원"
    assert sr._printed(777, None) == "777"
    assert sr._printed(None, "(단위: 천원)") == "None"


def _f(**kw):
    base = {"status": "pending", "machine_verdict": "clean", "machine_current": True,
            "machine_audit": False, "machine_counts": {}}
    base.update(kw)
    return base


def test_target_reason():
    assert sr._target_reason(_f()) is None                                   # clean, not drawn
    assert sr._target_reason(_f(machine_audit=True)) == "audit"
    assert sr._target_reason(_f(machine_verdict="no_source")) == "no_source"
    assert sr._target_reason(_f(machine_verdict="error")) == "error"
    assert sr._target_reason(_f(machine_verdict="mismatch")) is None         # machine registers these
    assert sr._target_reason(_f(machine_verdict="no_structure")) is None
    assert sr._target_reason(_f(machine_verdict="no_structure",
                                machine_counts={"db_tables": 3})) == "no_structure"
    assert sr._target_reason(_f(machine_current=False, machine_audit=True)) is None   # stale check
    assert sr._target_reason(_f(status="passed", machine_audit=True)) is None
    assert sr._target_reason(_f(machine_verdict=None)) is None


def test_render_biz_table_caps_rows():
    t = {"table_ord": 1, "domain": "sales", "metric": "sales",
         "grid": [["a", "b"]] * (sr.MAX_ROWS_SHOWN + 5)}
    out = sr.render_biz_table(t)
    assert "행 생략" in out and out.count("\n") == sr.MAX_ROWS_SHOWN + 1
