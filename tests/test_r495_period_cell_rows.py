"""R495 - a period word printed in a cell beside the name ('X | 당기' / 'X | 전기') drops that row only."""
from types import SimpleNamespace

from fin2.extract import note_scope as S


def test_pair_marks_the_prior_row_only():
    rows = [["태광실업(주)", "당기", "-", "9,299"],
            ["태광실업(주)", "전기", "-", "558"],
            ["(주)지메텍", "당기 1분기", "-", "1"],
            ["(주)지메텍", "전기", "-", "456,891"]]
    assert S.period_cell_prior_rows(rows) == {1: 1, 3: 1}


def test_unpaired_column_is_left_alone():
    # dividends paid in the current period: '전기' names the year the dividend belongs to
    rows = [["결산배당", "전기", "1,000"], ["중간배당", "당기", "500"]]
    assert S.period_cell_prior_rows(rows) == {}


def test_label_cell_and_header_rows_are_not_read():
    rows = [["전기", "1,000"], ["당기", "2,000"],
            ["구분", "당기", "전기"], ["구분", "당기", "전기"]]
    assert S.period_cell_prior_rows(rows) == {}


def _line(row_order, label):
    return SimpleNamespace(statement="note", basis="separate", table_seq=1, row_order=row_order, label_raw=label)


def test_prior_cell_row_opens_no_block():
    # '전분기' is the own label of the first entity's second row (the name cell is rowspan-covered)
    lines = [_line(0, "(주)젤텍>당분기"), _line(1, "전분기"), _line(2, "서흥아메리카>당분기"), _line(3, "전분기")]
    marks = [("separate", 1, 1, 1), ("separate", 1, 3, 1),
             ("separate", 1, 1, S.PRIOR_CELL_ROW), ("separate", 1, 3, S.PRIOR_CELL_ROW)]
    assert S.prior_row_block_keys(lines, marks) == {("separate", 1, 1), ("separate", 1, 3)}
