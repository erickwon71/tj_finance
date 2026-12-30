"""mn102 - a table whose amounts are stored multi-amount prints of the source is no extra table."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


def _cell(row, label, value_won=None, value_raw=None):
    return SimpleNamespace(basis="consolidated", table_seq=1, row_order=row, label_raw=label, col_index=0,
                           col_label="옵션당공정가치(원)", value_won=value_won, adecimal=None, value_raw=value_raw)


def _compare(prints):
    db = mn.tables_from_rows([_cell(0, "1차", value_raw="8,183"),
                              _cell(1, "9차", value_raw="373,226 409,961 448,673"),
                              _cell(2, "10차", value_raw="368,592 408,692 447,904")])
    # the source side reads no amount from the stacked cells, so the only source amount is the plain one
    src = mn.SrcTable(0, "consolidated", amounts=[(8183, "1차", 0)])
    src.alt_amounts = list(src.amounts)
    src.values = src.alt_values = (8183,)
    src.valueset = mn.Counter(src.values)
    src.multi_prints = set(prints)
    return mn.compare(db, [src], True)


_PRINTS = {"373,226409,961448,673", "368,592408,692447,904"}


def test_table_of_stored_prints_is_not_extra():
    res = _compare(_PRINTS)
    assert res.findings == []
    assert res.counts["by_multi_print"] == 1


def test_a_print_the_source_lacks_keeps_the_table_extra():
    assert [f["kind"] for f in _compare({"373,226409,961448,673"}).findings] == ["extra_table"]


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN102_MULTI_PRINT_TABLE", False)
    assert [f["kind"] for f in _compare(_PRINTS).findings] == ["extra_table"]
