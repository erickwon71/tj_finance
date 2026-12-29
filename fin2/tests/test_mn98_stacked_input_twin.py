"""mn98 (2026-12-29): the stored first line of a stacked valuation-input cell (R427-b) is not an extra DB cell."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402

_CELL = "50,800원&cr;65.66%&cr;1.168%&cr;6.212%&cr;18.500원&cr;47회"


def test_stacked_input_cell_is_still_no_source_amount():
    assert mn._read_source_cell(_CELL) is None


def test_first_line_of_stacked_input_cell_reads_as_the_stored_amount():
    assert mn._STACKED_INPUT_CELL.match(_CELL)
    assert mn._read_source_cell(_CELL.split("&cr;")[0]) == 50800
