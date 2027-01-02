"""R538: a blank or renamed '자산총계' is read from the printed '자본과부채총계' when the identity proves it."""
import pytest

from fin2.layer3.combine import _total_assets_from_liabilities_and_equity as fill
from fin2.layer3.combine import _total_liabilities_from_le_total as fill_tl


def _row(label, value, **kw):
    return {"statement": "BS", "label_raw": label, "value_won": value, "table_seq": 0, "row_order": 45, **kw}


def _run(rows, tl=87_773_632_954, te=171_717_777_085, ta=None, conflicts=None):
    confirmed = {"bs.total_liabilities": tl, "bs.total_equity": te}
    if ta is not None:
        confirmed["bs.total_assets"] = ta
    cands: dict = {}
    fill(cands, confirmed, conflicts if conflicts is not None else {}, rows)
    return confirmed.get("bs.total_assets"), cands


@pytest.mark.parametrize("label", ["자본과부채총계", "부채와자본총계", "부채및자본총계", "부  채  와   자  본  총  계"])
def test_fills_from_printed_total(label):
    assert _run([_row(label, 259_491_410_039)])[0] == 259_491_410_039


def test_identity_must_close():
    assert _run([_row("자본과부채총계", 259_491_410_050)])[0] is None


def test_other_labels_and_statements_are_ignored():
    assert _run([_row("보고부문 자산", 259_491_410_039)])[0] is None
    assert _run([_row("자본과부채총계", 259_491_410_039, statement="SCE")])[0] is None


def test_resolved_value_is_kept():
    assert _run([_row("자본과부채총계", 259_491_410_039)], ta=1)[0] == 1


def test_missing_side_proves_nothing():
    assert _run([_row("자본과부채총계", 259_491_410_039)], tl=None)[0] is None


def test_held_conflict_is_settled_and_provenance_carried():
    conflicts = {"bs.total_assets": [{"value": 5}, {"value": 259_491_410_039}]}
    value, cands = _run([_row("자본과부채총계", 259_491_410_039, amended=True, amended_by="R2")], conflicts=conflicts)
    assert value == 259_491_410_039 and conflicts == {}
    assert cands["bs.total_assets"][0]["amended_by"] == "R2"


def test_current_plus_noncurrent_assets_prove_it_without_equity():
    confirmed = {"bs.current_assets": 12_371_542_225, "bs.noncurrent_assets": 6_282_082_541}
    fill({}, confirmed, {}, [_row("자본과부채총계", 18_653_624_766)])
    assert confirmed["bs.total_assets"] == 18_653_624_766


def _tl(rows, te, cands=None, **confirmed):
    c = {"bs.total_equity": te, **{k.replace("_", ".", 1): v for k, v in confirmed.items()}}
    fill_tl(cands or {}, c, {}, rows)
    return c.get("bs.total_liabilities")


def test_liabilities_from_bare_total_row_of_the_liabilities_section():
    le, total = _row("자본과부채총계", 464_749_775_946), _row("합계", 251_062_444_661, section_path="부채")
    assert _tl([le, total], 213_687_331_285) == 251_062_444_661
    assert _tl([le, dict(total, section_path="자산")], 213_687_331_285) is None
    assert _tl([le, dict(total, value_won=251_062_444_000)], 213_687_331_285) is None


def test_liabilities_from_current_and_noncurrent():
    assert _tl([_row("부채및자본총계", 11_327_942_010)], 10_597_654_574,
               bs_current_liabilities=328_530, bs_noncurrent_liabilities=729_958_906) == 730_287_436


def test_second_balance_sheet_is_told_apart_by_equity():
    rows = [_row("자본과부채총계", 6_915_173_014), _row("부채및자본총계", 15_615_768_278)]
    cands = {"bs.total_liabilities": [{"value": 689_196_131}, {"value": 3_789_163_498}]}
    assert _tl(rows, 6_225_976_883, cands) == 689_196_131


def test_printed_total_alone_does_not_give_liabilities():
    assert _tl([_row("자본과부채총계", 100)], 60) is None
