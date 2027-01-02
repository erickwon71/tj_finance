"""R534 - a newline of the XML source between '-' and a blank SPAN is no printed line break: '-        63,424' is negative."""
import re

import pytest

import parser.xml.dart_xml_parser as dxp
from parser.common.amount_normalizer import parse_amount


def _cell(cell: str, title: str = "3. 연결재무제표 주석") -> str:
    doc = f'<SECTION-1><TITLE>{title}</TITLE><TR><TD>합  계</TD><TD W="1">{cell}</TD></TR></SECTION-1>'
    return re.search(r'<TD W="1">.*?</TD>', dxp.sanitize_dart_xml(doc.encode()).decode(), re.DOTALL).group(0)


def _read(cell: str, **kw):
    return parse_amount(re.sub(r"<[^>]*>", "", _cell(cell, **kw)).replace("&#10;", "\n"), 1)


@pytest.mark.parametrize("cell,value", [
    ("-\n<SPAN>        </SPAN>63,424\n", -63424),          # 20240814001759 table 60
    ("-\n<SPAN>      </SPAN>243,151 \n", -243151),         # 20240712000443 table 19
    ("-\n<SPAN>   </SPAN>2,920,619\n", -2920619),          # 20240814003734 table 42
    ("-\r\n<SPAN></SPAN>1,091\r\n", -1091),
    ("-\n<SPAN>  </SPAN>764\n", -764),
])
def test_source_newline_is_no_line_break(cell, value, monkeypatch):
    assert _read(cell) == value
    monkeypatch.setattr(dxp, "_R534_SOURCE_NEWLINE_AFTER_MINUS", False)
    assert _read(cell) is None


@pytest.mark.parametrize("cell", [
    "-&cr;3,272,017",                                      # R296-b: a printed line break
    "-&cr;<SPAN>   </SPAN>\n3,272,017",
    "- &cr;- &cr;1,473,000,000",                           # R301
    "&cr;-&cr; 154,353",                                   # R525
    "\n<P>-</P>\n<P>35,000,000</P>\n",                     # 20190813000455: two paragraphs
    "-\n<SPAN>   </SPAN>1,000&cr;2,000",
])
def test_printed_line_breaks_are_untouched(cell, monkeypatch):
    on = _cell(cell)
    monkeypatch.setattr(dxp, "_R534_SOURCE_NEWLINE_AFTER_MINUS", False)
    assert on == _cell(cell)


def test_only_the_notes_are_changed():
    assert "-\n" in _cell("-\n<SPAN>  </SPAN>1,091\n", title="1. 요약재무정보")
