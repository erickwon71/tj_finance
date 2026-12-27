"""mn77 - a stored multi-amount print that the source prints in a current-period cell is no extra DB cell."""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


def _cell(row, label, value_won=None, value_raw=None):
    return SimpleNamespace(basis="consolidated", table_seq=1, row_order=row, label_raw=label, col_index=0,
                           col_label="당기", value_won=value_won, adecimal=None, value_raw=value_raw)


def _compare(prints):
    db = mn.tables_from_rows([_cell(0, "토지", 1000000), _cell(1, "건물", 2000000),
                              _cell(2, "차입금", value_raw="626,760  500,000")])
    src = mn.SrcTable(0, "consolidated", amounts=[(1000000, "토지", "당기"), (2000000, "건물", "당기")])
    src.alt_amounts = list(src.amounts)
    src.values = src.alt_values = (1000000, 2000000)
    src.valueset = Counter(src.values)
    src.labels = frozenset(("토지", "건물"))
    src.multi_prints = set(prints)
    return mn.compare(db, [src], True)


def test_same_print_is_not_extra():
    res = _compare({"626,760500,000"})
    assert res.findings == []
    assert res.counts["same_multi_print"] == 1


@pytest.mark.parametrize("prints", [set(), {"626,760900,000"}])
def test_other_print_stays_extra(prints):
    assert [f["kind"] for f in _compare(prints).findings] == ["extra_cell"]


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN77_SAME_MULTI_PRINT", False)
    assert [f["kind"] for f in _compare({"626,760500,000"}).findings] == ["extra_cell"]


def test_print_cut_at_cap_matches_by_start():
    raw = "2,884,127     3,410,000     3,508,563         28,000         12,800 "[:mn._RAW_CAP]
    full = mn._multi_print(raw + "       113,000")
    assert mn._same_multi_print(raw, {full})
    assert not mn._same_multi_print("2,884,127 3,410,000", {full})


def test_single_amount_is_no_multi_print():
    assert mn._multi_print("8,300원(주1)") == ""
