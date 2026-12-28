"""mn86: a stacked row whose per-line names are not in the first text cell is split line by line."""
from fin2.verification import machine_note as mn

_CR = mn._CR


def _cell(*lines):
    return _CR.join(lines)


# 20220630000614 table 71
def test_inner_name_column_is_split_with_the_amounts():
    row = ["", "(주)프라이맥스", _cell("금융리스 및", "일반대출"), _cell("A은행", "B은행", "C은행"),
           _cell("상환일", "까지"), _cell("4,000,000", "3,600,000", "2,141,760")]
    got = mn._inner_stacked_lines(row)
    assert [lab for lab, _ in got] == ["A은행", "B은행", "C은행"]
    assert [items[0][1] for _, items in got] == ["4,000,000", "3,600,000", "2,141,760"]


def test_no_name_column_with_the_same_line_count_is_left_alone():
    row = ["합계", _cell("금융리스 및", "일반대출"), _cell("4,000,000", "3,600,000", "2,141,760")]
    assert mn._inner_stacked_lines(row) is None


def test_amount_columns_with_unlike_line_counts_are_left_alone():
    row = ["회사", _cell("A", "B", "C"), _cell("1,000", "2,000", "3,000"), "4,000"]
    assert mn._inner_stacked_lines(row) is None


def test_two_lines_are_not_enough():
    row = ["회사", _cell("A", "B"), _cell("1,000", "2,000")]
    assert mn._inner_stacked_lines(row) is None
