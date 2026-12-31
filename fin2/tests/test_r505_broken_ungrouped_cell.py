"""R505: a number without thousands commas broken by a line break, glued bracket or space keeps its row (print only)."""
import pytest

from fin2.extract import report_lines as rl
from fin2.verification import machine_note as mn


@pytest.mark.parametrize("cell", [
    "37327\n6",                                  # Ramtech 20200330002894: '373,276' broken in two, no comma
    "18438\n-",                                  # DIO 20170515001229: value line over a dash line
    "313\n-",                                    # (see below: 3 digits stay out)
])
def test_line_broken_shapes(cell):
    assert rl.is_broken_ungrouped_cell(cell) is (not cell.startswith("313"))


@pytest.mark.parametrize("cell", ["5557(6)", "159 475                    (INR 9,538)"])
def test_glued_and_spaced_shapes(cell):
    assert rl.is_broken_ungrouped_cell(cell)


@pytest.mark.parametrize("cell", [
    "37327", "1,234\n5", "2017\n2018", "20170101\n20171231", "2017(1)", "2018 3 31", "1 234",
    "12345\n주석", "159 475", "USD 1,000", "-\n-", "",
])
def test_other_cells_stay_out(cell):
    assert not rl.is_broken_ungrouped_cell(cell)


def test_switch(monkeypatch):
    monkeypatch.setattr(rl, "_R505_BROKEN_UNGROUPED", False)
    assert not rl.is_broken_ungrouped_cell("37327\n6")


@pytest.mark.parametrize("cell,value", [
    ("37327\n6", 373276), ("5557(6)", 5557), ("18438\n-", 18438),
    ("159 475                    (INR 9,538)", 159475),
])
def test_machine_reads_the_stored_print(cell, value):
    assert mn._read_db_raw(cell) == value
