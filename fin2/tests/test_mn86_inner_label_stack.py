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


# mn90: 20140530000185 table 129 - '2,039' is year-shaped but belongs to the stack
def test_year_shaped_line_does_not_reject_the_inner_stack(monkeypatch):
    row = [_cell("제23기", "1분기"), _cell("매출채권", "미수금", "선급금"), _cell("54,696", "2,039", "5,187"), _cell("776", "6", "1")]
    got = mn._inner_stacked_lines(row)
    assert got[1] == ("미수금", [(2, "2,039"), (3, "6")]) and got[2] == ("선급금", [(2, "5,187"), (3, "1")])
    monkeypatch.setattr(mn, "_MN90_INNER_NUMLIKE", False)
    assert mn._inner_stacked_lines(row) is None


def test_no_name_column_with_the_same_line_count_is_left_alone():
    row = ["합계", _cell("금융리스 및", "일반대출"), _cell("4,000,000", "3,600,000", "2,141,760")]
    assert mn._inner_stacked_lines(row) is None


def test_amount_columns_with_unlike_line_counts_are_left_alone():
    row = ["회사", _cell("A", "B", "C"), _cell("1,000", "2,000", "3,000"), _cell("4,000", "5,000")]
    assert mn._inner_stacked_lines(row) is None


# mn90: 20170330000872 table 30 - the loader (R296-c) keeps a one-line amount on the row's own label and splits the stack
def test_one_line_amount_beside_the_stack_stays_on_the_base_row():
    row = [_cell("토지", "건물"), "9,628,608", _cell("기업구매자금", "무역금융", "일반자금"), _cell("2,223,570", "4,175,000", "2,508,475")]
    got = mn._inner_stacked_lines(row)
    assert got[0][1] == [(1, "9,628,608")]
    assert got[1:] == [("기업구매자금", [(3, "2,223,570")]), ("무역금융", [(3, "4,175,000")]), ("일반자금", [(3, "2,508,475")])]


def test_two_lines_are_not_enough():
    row = ["회사", _cell("A", "B"), _cell("1,000", "2,000")]
    assert mn._inner_stacked_lines(row) is None
