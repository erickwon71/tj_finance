"""R525 - a lone dash line above an amount line is no minus sign, whatever blank lines or spaces stand between them."""
import re

import pytest
from lxml import etree

import fin2.extract.report_lines as rl
import parser.xml.dart_xml_parser as dxp
from parser.common.amount_normalizer import parse_amount


def _sanitized(cell: str, title: str = "3. 재무제표 주석") -> str:
    doc = f'<SECTION-1><TITLE>{title}</TITLE><TR><TD>가</TD><TD W="1">{cell}</TD></TR></SECTION-1>'
    return dxp.sanitize_dart_xml(doc.encode()).decode()


def _read(cell: str):
    """The cell as the loader sees it after the byte stage."""
    out = re.search(r'<TD W="1">.*?</TD>', _sanitized(cell), re.DOTALL).group(0)
    return parse_amount(re.sub(r"<[^>]*>", "", out).replace("&#10;", "\n"), 1)


@pytest.mark.parametrize("cell", [
    "&cr;-&cr; 154,353",                 # 성우전자 20161114001949 table 42
    "&cr;- &cr;130,866 ",                # 20140331002721
    "-&cr;-&cr;-&cr;72,070,290",         # 20140527000071
    "-&cr;&cr;-&cr;&cr;10,000",          # 20140530000574
])
def test_dash_line_is_no_minus_sign(cell, monkeypatch):
    assert _read(cell) is None
    monkeypatch.setattr(dxp, "_R525_DASH_BLANK_LINES", False)
    assert _read(cell) < 0


@pytest.mark.parametrize("cell,value", [
    ("- 1,234", -1234), ("-1,234", -1234), ("&cr;-1,234", -1234), ("&cr;- 154,353&cr;", -154353), ("&cr;(1,234)", -1234),
])
def test_a_minus_on_the_same_line_stays_negative(cell, value):
    assert _read(cell) == value


def test_text_before_the_dash_is_left_alone():
    assert "&#10;" not in _sanitized("가-&cr; 1,000")


def test_first_row_with_only_such_a_cell_is_no_header(monkeypatch):
    # 20151113001218 table 8: the row's only amount is '-&cr;&cr;464,121'
    table = etree.fromstring(
        "<TABLE><TR><TD>구분</TD><TD>공정가치</TD><TD>기법</TD></TR>"
        "<TR><TD>통화선도자산통화선도부채</TD><TD>-&#10;&#10;464,121</TD><TD>할인된 현금흐름</TD></TR>"
        "<TR><TD>비상장주식</TD><TD>737,142</TD><TD>할인된 현금흐름</TD></TR></TABLE>")
    assert rl._grid_header_split(table, note=True)[1] == 1
    assert rl._grid_header_split(table)[1] == 2                       # body statements keep the old boundary
    monkeypatch.setattr(rl, "_R525_DASH_LINES_END_HEADER", False)
    assert rl._grid_header_split(table, note=True)[1] == 2            # the row was read as header and vanished


def test_only_the_notes_are_changed():
    assert "&#10;" in _sanitized("&cr;-&cr; 154,353")
    assert "&#10;" not in _sanitized("&cr;-&cr; 154,353", title="1. 사업의 내용")
