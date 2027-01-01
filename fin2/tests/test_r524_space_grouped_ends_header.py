"""R524 - a first data row whose only amount is printed with space thousands ('300 000') is not read as a header row."""
import pytest
from lxml import etree

import parser.common.amount_normalizer as an
from parser.common.amount_normalizer import is_space_grouped_amount, parse_amount, r278b_scope
from fin2.extract.report_lines import _grid_header_split


@pytest.mark.parametrize("text", ["300 000", "8 620", "231 750 ", "860 400 551", "1 300 000"])
def test_space_grouped_amounts(text):
    with r278b_scope(2015):
        assert is_space_grouped_amount(text)
        assert parse_amount(text) is not None       # the reader already joins exactly these cells


@pytest.mark.parametrize("text", [
    "", "300", "137 137", "0 000", "2015 300", "12 31", "2015 12 31", "300,000", "제 300 000", "366\n365", "300 000원", "1 2,345",
])
def test_other_cells(text):
    with r278b_scope(2015):
        assert not is_space_grouped_amount(text)


def test_only_fy2014_and_later():
    with r278b_scope(2013):
        assert not is_space_grouped_amount("300 000")
    assert not is_space_grouped_amount("300 000")   # outside an extraction


# 20151116001163, consolidated note table 10
_TABLE = """<TABLE><THEAD><TR><TH COLSPAN="2">(단위: 천원)</TH></TR><TR><TH>구 분</TH><TH>금 액</TH></TR></THEAD><TBODY>
<TR><TD>Ⅰ. 식별가능한 취득자산</TD><TD>300 000</TD></TR><TR><TD>현금및현금성자산</TD><TD>300,000</TD></TR>
<TR><TD>Ⅱ. 식별가능한 인수부채</TD><TD>-</TD></TR></TBODY></TABLE>"""


def test_first_data_row_is_not_swallowed(monkeypatch):
    table = etree.fromstring(_TABLE)
    with r278b_scope(2015):
        assert _grid_header_split(table)[1] == 2
        monkeypatch.setattr(an, "_R524_SPACE_GROUPED_ENDS_HEADER", False)
        assert _grid_header_split(table)[1] == 3    # before R524 the row was part of the header
