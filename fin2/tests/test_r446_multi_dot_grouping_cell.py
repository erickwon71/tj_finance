"""R446: a '.'-grouped amount with two or more dots is an unreadable printed cell (row kept, value NULL)."""
import parser.xml.table_extractor as te
from parser.xml.table_extractor import unresolved_dot_cell_indices


def test_multi_dot_cells_are_unreadable():
    cells = ["3.255.883", "(1.049.452)", "-6.729.527", "399.905.880", "-", "3,255,883"]
    assert unresolved_dot_cell_indices(cells, "현금및현금성자산") == [0, 1, 2, 3]


def test_other_cells_stay_out(monkeypatch):
    cells = ["2023.12.31", "23.12.31", "12.5", "1.2.3", "3.255", "1,234.5", "600.000", "10.10.10.10", "1.234.5678"]
    on = [unresolved_dot_cell_indices([c], "항목") for c in cells]
    monkeypatch.setattr(te, "_R446_MULTI_DOT_GROUPING", False)
    off = [unresolved_dot_cell_indices([c], "항목") for c in cells]
    assert on == off          # none of these is a multi-dot thousands grouping: nothing changes


def test_eps_row_stays_out():
    assert unresolved_dot_cell_indices(["3.255.883"], "기본주당이익") == []


def test_switch_off(monkeypatch):
    monkeypatch.setattr(te, "_R446_MULTI_DOT_GROUPING", False)
    assert unresolved_dot_cell_indices(["3.255.883"], "합계") == []
