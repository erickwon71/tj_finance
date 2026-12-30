"""R492 - a 1-2 digit fraction without a comma is a printed decimal: the R158 prefix rule must not replace it with a
same-row amount. Cells are from the source filings of the note extra_row issues."""
import pytest

from parser.xml import table_extractor as te


@pytest.mark.parametrize("cells", [
    ["35.5", "10.00", "355,000,000", "86,134,417"],        # 컴퍼니케이 20250813001311 fund units
    ["12.75", "2.63", "1,275,000", "1,275,000"],           # 원익머트리얼즈 20170515001451
    ["25.5 ", "3.00", "2,550,000", "2,423,151"],           # 원익머트리얼즈 20150331003464
    ["1,157", "1,157", "115.7", "(115.7)"],                # CNT85 20230511000780 sensitivity
])
def test_printed_decimal_is_not_replaced_by_the_sibling_amount(cells):
    assert te._repair_dot_grouped_cells(cells, "x") == cells


def test_comma_grouped_cells_are_still_read_by_r158():
    assert te._repair_dot_grouped_cells(["10,590,556.9", "10,590,556,900"], "x")[0] == "10590556900"
    assert te._repair_dot_grouped_cells(["14,409,591.72", "14,409,591,720"], "x")[0] == "14409591720"


def test_commaless_three_digit_fraction_is_still_read_by_r158():
    assert te._repair_dot_grouped_cells(["(14.876)", "(14,876)"], "x")[0] == "(14876)"


def test_r158b_zero_fraction_is_unchanged():
    assert te._repair_dot_grouped_cells(["355.0", "355"], "x")[0] == "355"


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(te, "_R492_COMMALESS_SHORT_FRACTION_IS_DECIMAL", False)
    assert te._repair_dot_grouped_cells(["35.5", "355,000,000"], "x")[0] == "355000000"
