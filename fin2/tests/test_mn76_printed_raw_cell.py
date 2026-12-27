"""mn76 - an amount the DB keeps only as printed text (value_raw, no value_won) is stored, not missing."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


def _cell(label, raw, col_index=0):
    return SimpleNamespace(basis="consolidated", table_seq=1, row_order=0, label_raw=label, col_index=col_index,
                           col_label="당기", value_won=None, adecimal=None, value_raw=raw)


@pytest.mark.parametrize("raw,amount", [
    ("(10,170,07\n4\n)", -10170074),      # digits broken by line breaks inside the brackets (POSCO 2014)
    ("(1\n,\n536,365)", -1536365),
    ("538.897", 538897),                  # dot-grouped thousands (케이피엠테크)
    ("281,457\n9,595", 9595),             # second amount of a two-amount cell (S-Oil)
    ("324,720 (104,087)", -104087),
])
def test_printed_cell_holds_the_amount(raw, amount):
    tables = mn.tables_from_rows([_cell("금융부채", "1,000,000", 1), _cell("금융부채", raw)])
    skipped = [(lab, set(v), lead) for lab, v, lead in tables[0].skipped if v]
    assert mn._take_skipped(skipped, amount, "금융부채")


def test_small_amount_needs_a_like_label():
    tables = mn.tables_from_rows([_cell("금융부채", "1,000,000", 1), _cell("자기주식", "281,457\n9,595")])
    skipped = [(lab, set(v), lead) for lab, v, lead in tables[0].skipped if v]
    assert not mn._take_skipped(skipped, 9595, "우선주")


def test_amount_the_cell_does_not_print_stays_missing():
    tables = mn.tables_from_rows([_cell("금융부채", "1,000,000", 1), _cell("금융부채", "(10,170,07\n4\n)")])
    skipped = [(lab, set(v), lead) for lab, v, lead in tables[0].skipped if v]
    assert not mn._take_skipped(skipped, -10612712, "금융부채")


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN76_PRINTED_RAW_CELL", False)
    tables = mn.tables_from_rows([_cell("금융부채", "1,000,000", 1), _cell("금융부채", "538.897")])
    skipped = [(lab, set(v), lead) for lab, v, lead in tables[0].skipped if v]
    assert not mn._take_skipped(skipped, 538897, "금융부채")
