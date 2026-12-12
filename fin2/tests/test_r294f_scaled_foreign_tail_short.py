"""R294-f - a parenthesised foreign amount of 1-2 digits is accepted when it carries a scale word
('79,646&cr;(USD 70백만)'); without the word the bare-number guard still refuses it (R6)."""
import pytest

from fin2.extract.report_lines import split_amount_with_tail


@pytest.mark.parametrize("cell,expected", [
    ("79,646(USD 70백만)", "79,646"),
    ("22,756&cr;(USD 20백만)", "22,756"),
    ("22,756\n(USD 20백만)", "22,756"),
    ("227,560(USD 200백만)", "227,560"),
])
def test_short_scaled_foreign_tail_is_read(cell, expected):
    assert split_amount_with_tail(cell) == expected


@pytest.mark.parametrize("cell", [
    "1,234(NO 5)",
    "1,234 (주 5만)",
    "(US$ 5,717,069 포함)",
    "1,234 (주 5만)x",
])
def test_other_tails_stay_refused(cell):
    assert split_amount_with_tail(cell) is None
