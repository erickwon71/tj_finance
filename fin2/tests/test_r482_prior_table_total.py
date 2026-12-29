"""R482: the '합계' row under '2018-12-31 | 전기말' of a prior-only share table is a prior figure (JYP 20200330003245)."""
from types import SimpleNamespace

from fin2.extract import note_scope as ns


def _line(row: int, label: str):
    return SimpleNamespace(statement="note", basis="separate", table_seq=1, row_order=row, label_raw=label)


def _balance(row: int, kind: str, exact: bool = False):
    return ("separate", 1, row, (kind, True, exact))


def _run(labels: dict, marks: list) -> set:
    return {k[2] for k in ns.prior_row_block_keys([_line(r, l) for r, l in labels.items()], marks=marks)}


PRIOR_ONLY = {0: "2018-01-01>전기초", 1: "2018-05-08>주식매입선택권행사", 2: "2018-12-31>전기말", 3: "합계"}
PRIOR_MARKS = [_balance(0, ns.PRIOR_OPEN), _balance(2, ns.PRIOR_END)]


def test_total_of_prior_only_table_is_prior():
    assert _run(PRIOR_ONLY, PRIOR_MARKS) == {0, 1, 2, 3}


def test_switch_off_keeps_the_total(monkeypatch):
    monkeypatch.setattr(ns, "_R482_PRIOR_TOTAL_CLOSES_BLOCK", False)
    assert _run(PRIOR_ONLY, PRIOR_MARKS) == {0, 1, 2}


def test_current_rows_above_keep_their_total():
    labels = {0: "당기초", 1: "당기말", 2: "전기초", 3: "2018-12-31>전기말", 4: "합계"}
    marks = [_balance(0, ns.CURRENT_OPEN), _balance(1, ns.CURRENT_END),
             _balance(2, ns.PRIOR_OPEN), _balance(3, ns.PRIOR_END)]
    assert 4 not in _run(labels, marks)


def test_rows_other_than_totals_stay():
    labels = dict(PRIOR_ONLY, **{})
    labels[4] = "행사"
    assert not {3, 4} & _run(labels, PRIOR_MARKS)


def test_table_not_opening_with_the_prior_opening_is_left_alone():
    labels = {0: "기초", 1: "전기초", 2: "2018-12-31>전기말", 3: "합계"}
    marks = [_balance(1, ns.PRIOR_OPEN), _balance(2, ns.PRIOR_END)]
    assert 3 not in _run(labels, marks)
