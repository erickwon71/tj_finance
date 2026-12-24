"""R443 - a table printed without THEAD that starts straight with a data row (text label + 2+ comma-grouped
amounts) keeps that row as body; the forced one-row header used to swallow it."""
import pytest
from lxml import etree

import fin2.extract.report_lines as rl
from fin2.extract.report_lines import _grid_header_split, _row_is_labelled_amount_row

_HEADERLESS = """<TABLE><TBODY>
<TR><TD>취득원가</TD><TD>60,784,488</TD><TD>27,605,579</TD><TD>5,466,077</TD></TR>
<TR><TD>국고보조금</TD><TD>-</TD><TD>-</TD><TD>-</TD></TR>
<TR><TD>감가상각누계액</TD><TD>-</TD><TD>(8,643,282)</TD><TD>(2,996,359)</TD></TR></TBODY></TABLE>"""

_YEAR_HEADER = """<TABLE><TBODY>
<TR><TD>구분</TD><TD>2014</TD><TD>2013</TD></TR>
<TR><TD>토지</TD><TD>1,000</TD><TD>2,000</TD></TR></TBODY></TABLE>"""


def test_headerless_first_row_stays_body(monkeypatch):
    table = etree.fromstring(_HEADERLESS)
    _, n_on, _, _ = _grid_header_split(table)
    assert n_on == 0
    monkeypatch.setattr(rl, "_R443_HEADERLESS_FIRST_DATA_ROW", False)
    _, n_off, _, _ = _grid_header_split(table)
    assert n_off == 1                                   # before R443 the 취득원가 row was forced into the header


def test_year_header_row_is_still_header():
    table = etree.fromstring(_YEAR_HEADER)
    _, n, _, _ = _grid_header_split(table)
    assert n == 1


@pytest.mark.parametrize("cells,expected", [
    (["취득원가", "60,784,488", "27,605,579"], True),
    (["(*)", "1.일시적차이로 인한 기말 순이연법인세부채", "(232,207)", "220,307"], True),   # footnote marker cell first
    (["구분", "2014", "2013"], False),
    (["취득원가", "60,784,488", "-"], False),            # only one grouped amount: not enough to call it data
    (["1,000", "2,000", "3,000"], False),                # no text label
    (["(*)", "(232,207)", "220,307"], False),            # a marker is not a label
])
def test_labelled_amount_row(cells, expected):
    class C:                                              # minimal grid cell stand-in
        def __init__(self, text):
            self.text, self.inherited = text, False
    assert _row_is_labelled_amount_row([C(t) for t in cells]) is expected
