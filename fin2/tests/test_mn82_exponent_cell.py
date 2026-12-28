"""mn82 (2026-12-28): an exponent-notation cell ('2.319E+10') is read on the source side like the loader reads it."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


@pytest.mark.parametrize("cell,value", [
    ("2.319E+10", 23_190_000_000), ("(2.319E+10)", -23_190_000_000), ("-2.319E+10", -23_190_000_000),
])
def test_exponent_cell_is_read(cell, value):
    assert mn._read_source_cell(cell) == value


@pytest.mark.parametrize("cell", ["2.3E-05", "E+10", "K2.319E+10호"])
def test_other_text_is_not_an_amount(cell):
    assert mn._read_source_cell(cell) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN82_EXPONENT_CELL", False)
    assert mn._read_source_cell("2.319E+10") is None
