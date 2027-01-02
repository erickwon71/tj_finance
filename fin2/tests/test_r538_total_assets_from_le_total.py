"""R538: a blank or renamed '자산총계' is read from the printed '자본과부채총계' when the identity proves it."""
import pytest

from fin2.layer3.combine import _total_assets_from_liabilities_and_equity as fill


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
