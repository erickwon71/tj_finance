"""mn75 - a decimal amount with its own unit ('6,149.72원/주', '1,607.56 원') is the rounded integer the loader stores."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


@pytest.mark.parametrize("cell,value", [
    ("6,149.72원/주", 6150), ("859.24원/주", 859), ("39,400.0원/주", 39400), ("1,607.56 원", 1608),
    ("(1,797.5)원/주", -1798), ("1,099.41 원", 1099),
])
def test_decimal_won_unit_cells(cell, value):
    assert mn._read_decimal_won_unit(cell) == value


@pytest.mark.parametrize("cell", ["6,149원/주", "1,161.20원", "1,161.20원/1USD", "61.20%", "1,099.41/$", "기본주당이익"])
def test_other_cells_are_left_alone(cell):
    assert mn._read_decimal_won_unit(cell) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN75_DECIMAL_WON_UNIT", False)
    assert mn._read_decimal_won_unit("6,149.72원/주") is None
