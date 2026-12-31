"""R502 - an ungrouped number with only one of its brackets keeps its row (NULL value, printed text)."""
import pytest

from fin2.extract import report_lines as rl
from parser.xml.table_extractor import parse_amount


@pytest.mark.parametrize("cell", ["(188769", "(4490", "188769)", "[4490", "(△4490"])
def test_one_bracket_ungrouped_number_is_an_unreadable_cell(cell):
    assert rl.is_unbalanced_ungrouped_cell(cell)
    assert parse_amount(cell) is None          # so without R502 the printed cell vanished


@pytest.mark.parametrize("cell", ["1)", "(123", "(2017", "2018)", "(4490)", "4490", "(188,769", "(2017.12", "", "-"])
def test_other_cells_are_left_alone(cell):
    assert not rl.is_unbalanced_ungrouped_cell(cell)


def test_switch_off(monkeypatch):
    monkeypatch.setattr(rl, "_R502_UNBALANCED_UNGROUPED", False)
    assert not rl.is_unbalanced_ungrouped_cell("(188769")
