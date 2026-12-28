"""mn87: a printed '&cr;' is a line break, not text, for the note machine.
(a) an unlabeled total row whose first cell holds only '&cr;' is a blank-label row (R375, the loader drops it);
(b) a header '&cr;전 기 말' names the prior period (R411, the loader leaves those columns out)."""
from lxml import etree

from fin2.verification import machine_note as mn


def _flags(grid):
    return mn._blank_label_flags(etree.Element("table"), grid)


def test_break_only_first_cell_is_a_blank_label_row():
    grid = [["구분", "당기", "전기"], ["영업손익", "(471,078)", "(670,695)"], ["&cr;", "(497,803)", "(621,910)"]]
    assert _flags(grid) == [False, False, True]


def test_label_with_a_break_is_still_a_label():
    grid = [["구분", "당기"], ["합&cr;계", "497,803"]]
    assert _flags(grid) == [False, False]


def test_break_only_label_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN87_BREAK_ONLY_LABEL_IS_BLANK", False)
    assert _flags([["&cr;", "497,803"]]) == [False]


_HEADER = [["구분", "당 반 기 말", "&cr;전   기   말"], ["", "취득원가", "취득원가"], ["비상장주식", "78,633", "78,633"]]


def test_header_with_a_break_names_the_prior_column():
    assert mn._prior_columns(_HEADER) == {2}


def test_header_break_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN87_BREAK_IN_HEADER_IS_SPACE", False)
    assert mn._prior_columns(_HEADER) == set()
