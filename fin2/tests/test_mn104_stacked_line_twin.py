"""mn104 - a stored cell that equals line k of a stacked cell whose line k names it is not extra."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402

# 바이오톡스텍 20161111000298 table 51: the prior columns stack two lines, the current ones three
_ROW = ["현금및현금성자산", "JPY 279,441,446&cr;USD 69.438.09&cr;EUR 634,407", "3,028,251&cr;76,125&cr;780,524",
        "JPY 283,089,305&cr;USD 275,393.75", "2,751,656&cr;322,761"]


def _cell(row, label, value_won):
    return SimpleNamespace(basis="consolidated", table_seq=1, row_order=row, label_raw=label, col_index=0,
                           col_label="당분기말>원화금액", value_won=value_won, adecimal=None, value_raw=None)


def _compare(cells):
    db = mn.tables_from_rows(cells)
    src = mn.SrcTable(0, "consolidated", amounts=[(3028251, "현금및현금성자산", 2), (8743, "매출채권", 2)])
    src.alt_amounts = list(src.amounts)
    src.values = src.alt_values = (3028251, 8743)
    src.valueset = mn.Counter(src.values)
    src.line_pairs = mn.Counter(mn._stacked_line_pairs(_ROW, {3, 4}))
    return mn.compare(db, [src], True)


_GOOD = [_cell(0, "현금및현금성자산>JPY 279,441,446", 3028251), _cell(1, "현금및현금성자산>USD 69.438.09", 76125),
         _cell(2, "현금및현금성자산>EUR 634,407", 780524), _cell(3, "매출채권", 8743)]


def test_pairs_skip_prior_columns():
    values = sorted(v for v, _ in mn._stacked_line_pairs(_ROW, {3, 4}))
    assert values == [76125, 780524, 3028251]


def test_stored_lines_are_not_extra():
    res = _compare(_GOOD)
    assert res.findings == []
    assert res.counts["stacked_line_twin"] == 2


def test_amount_under_another_line_name_stays_extra():
    swapped = [_GOOD[0], _cell(1, "현금및현금성자산>EUR 634,407", 76125), _GOOD[3]]
    assert [f["kind"] for f in _compare(swapped).findings] == ["extra_cell"]


def test_flipped_sign_stays_extra():
    flipped = [_GOOD[0], _cell(1, "현금및현금성자산>USD 69.438.09", -76125), _GOOD[3]]
    assert [f["kind"] for f in _compare(flipped).findings] == ["extra_cell"]
