"""mn42: a stored value_raw that prints several amounts joined by spaces is read by its first amount, like the source side."""
from fin2.verification import machine_note as mn


def test_first_amount_of_multi_amount_raw():
    assert mn._read_db_raw("2,500,000,000 2,400,000,000") == 2500000000
    assert mn._read_db_raw("41,215,049 33,678,028") == 41215049
    assert mn._read_db_raw("(1,234) (5,678)") == -1234


def test_single_and_split_digit_cells_unchanged():
    assert mn._read_db_raw("12 345") == 12345             # digits split by white space stay one number (mn29)
    assert mn._read_db_raw("1,234 5") is None             # not two grouped amounts
    assert mn._read_db_raw("1,702,128\n500,000") == 1702128


def test_switch_exists():
    assert mn._MN42_MULTI_AMOUNT_RAW is True
