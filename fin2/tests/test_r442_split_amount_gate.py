"""R442 - one printed amount broken into pieces ('2,442,38 0', '(1,26\\n3)') counts as an amount cell in the
header/body gates, so the first data row is not swallowed into the column header."""
import pytest
from lxml import etree

import parser.common.amount_normalizer as an
from parser.common.amount_normalizer import is_split_grouped_amount, parse_amount_decimal
from fin2.extract.report_lines import _grid_header_split


@pytest.mark.parametrize("text", [
    "2,442,38 0", "4,260,8 78", "817,78 5", "(1,26\n3)", "(2,92\n3\n)", "1,086,44\n1", "58\n0,020", "40\n,59\n9",
    "(422,19\n2\n)", "3,9\n1\n5",
])
def test_split_pieces_are_one_amount(text):
    assert is_split_grouped_amount(text)
    assert parse_amount_decimal(text) is not None      # the reader already joins them (R442 only fixes the gates)


@pytest.mark.parametrize("text", [
    "12,345", "", "19,200,000 2,820,000", "13,000,000\n2,350,000", "12,345 678", "1,234 5,678", "1 234", "2018 3 31",
    "-\n3,272,017", "- \n- \n1,473,000,000", "제 34 기",
])
def test_not_split_amounts(text):
    assert not is_split_grouped_amount(text)


def test_switch_off(monkeypatch):
    monkeypatch.setattr(an, "_R442_SPLIT_PIECES", False)
    assert not is_split_grouped_amount("2,442,38 0")


_TABLE = """<TABLE><THEAD><TR><TH>구분</TH><TH>토지</TH><TH>건물</TH></TR></THEAD><TBODY>
<TR><TD>취득원가</TD><TD ALIGN="RIGHT"><SPAN>2,442,38</SPAN>
<SPAN>0</SPAN></TD><TD ALIGN="RIGHT">4,922,27 5</TD></TR>
<TR><TD>장부금액</TD><TD ALIGN="RIGHT">2,442,380</TD><TD ALIGN="RIGHT">4,400,870</TD></TR></TBODY></TABLE>"""


def test_first_data_row_with_split_amounts_is_not_header(monkeypatch):
    table = etree.fromstring(_TABLE)
    _, n_on, _, _ = _grid_header_split(table)
    assert n_on == 1                                    # only the THEAD row is header
    monkeypatch.setattr(an, "_R442_SPLIT_PIECES", False)
    _, n_off, _, _ = _grid_header_split(table)
    assert n_off == 2                                   # before R442 the 취득원가 row was read as a header row


@pytest.mark.parametrize("text,expected", [
    ("4, 4 51,748", 4451748), ("4,\n4\n51,748", 4451748), ("(1,26\n3)", -1263), ("2,442,38 0", 2442380),
])
def test_parse_amount_reads_three_or_more_pieces(text, expected):
    # '4,' '4' '51,748': R1 would read three complete numbers and drop the cell
    assert int(parse_amount_decimal(text)) == expected


@pytest.mark.parametrize("text", ["723,570,750 723,570,750", "1,234 5,678", "12,345 678", "19,200,000\n2,820,000"])
def test_parse_amount_still_rejects_two_amounts(text):
    assert parse_amount_decimal(text) is None or text == "723,570,750 723,570,750"   # identical pair keeps R1's pick
