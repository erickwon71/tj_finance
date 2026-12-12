"""R294-g - a unit word, a footnote reference or a digit-free parenthesised remark after the first amount."""
import pytest

from fin2.extract.report_lines import split_amount_with_tail, tail_has_own_unit


@pytest.mark.parametrize("cell,expected", [
    ("93,916 주", "93,916"),
    ("35,992,704주", "35,992,704"),
    ("19,500원\n(단, 사채발행계약서에 정한 기준에 따라 전환가격은 조정될수 있음)", "19,500"),
    ("52,478 (주4)", "52,478"),
    ("1,234 (*1)", "1,234"),
    ("9,400,000,000&cr; (후순위)", "9,400,000,000"),
    ("13,400,000 &cr;(중소기업은행)", "13,400,000"),
])
def test_tail_is_read(cell, expected):
    assert split_amount_with_tail(cell) == expected


@pytest.mark.parametrize("cell", [
    "1,315원 (기존: 2,500원)",
    "111,059,114 &cr;(USD 47,625 포함)",
    "1,234 (주 5만)",
    "1,234(NO 5)",
    "1,234 주식회사",
])
def test_remark_with_a_digit_or_a_word_stays_refused(cell):
    assert split_amount_with_tail(cell) is None


def test_own_unit_is_not_scaled():
    assert tail_has_own_unit("93,916 주") and tail_has_own_unit("19,500원")
    assert not tail_has_own_unit("52,478 (주4)")
