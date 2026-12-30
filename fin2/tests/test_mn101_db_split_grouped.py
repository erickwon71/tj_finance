"""mn101: a stored value_raw holding one amount split by line breaks is read like the source cell."""
import pytest

from fin2.verification import machine_note as mn


@pytest.mark.parametrize("raw, expected", [
    ("(45,36\n\n7)", -45367),
    ("(2,12\n5\n)", -2125),
    ("(7,15\n5\n)", -7155),
    ("(6\n,376)", -6376),
    ("(1,26\n3)", -1263),
])
def test_split_print_small_amount(raw, expected):
    assert mn._read_db_raw(raw) == expected
    assert mn._read_db_raw(raw) == mn._read_source_cell(raw)


def test_large_split_print_stays_on_skipped_route():
    assert mn._read_db_raw("(10,170,07\n4\n)") is None


@pytest.mark.parametrize("raw, expected", [
    ("174,815\n(28,606)\n\n -(24,280)", 174815),   # several amounts in one cell: first one, as before
    ("53,626\n(508,215)-", 53626),
    ("-\n        63,424", None),                   # lone dash piece is not joined (R296-b / R301)
])
def test_other_cells_unchanged(raw, expected):
    assert mn._read_db_raw(raw) == expected


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN101_DB_SPLIT_GROUPED", False)
    assert mn._read_db_raw("(2,12\n5\n)") is None
