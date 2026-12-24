"""R432-c (2026-12-24) - the byte-level note gate (`_note_section_starts`) also opens for old-layout (2014) documents whose notes have no
'주석' section title: (a) a short marker line with a symbol/enumerator or '관한', (b) no marker: the first '1. …' heading after the first
현금흐름표 title cell. Also: a table whose only amounts sit in R296-marked cells still counts as a table with amount rows."""
from __future__ import annotations

import parser.xml.dart_xml_parser as dp
from parser.xml.section_detector import table_has_amount_rows
from lxml import etree

DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P>1. 사업의 개요</P>
<TABLE><TR><TD>현금흐름표</TD></TR></TABLE>
<TABLE><TR><TD>영업활동</TD><TD>1,000</TD></TR></TABLE>
<P><SPAN>&cr;1. 현금및현금성자산&cr;내역은 다음과 같습니다.</SPAN></P>
<TABLE><TR><TD>합계</TD><TD>25,500,000 &cr;4매 </TD></TR></TABLE>
</SECTION-1>
<SECTION-1><TITLE>XII. 부속명세서</TITLE><P>text</P></SECTION-1>
</BODY></DOCUMENT>""".encode()


def test_first_numbered_heading_after_cash_flow_opens_note_region():
    starts, notes = dp._note_section_starts(DOC)
    assert any(notes)
    first = [s for s, n in zip(starts, notes) if n][0]
    assert DOC[first:].startswith(b"<SPAN") or DOC[first:].startswith(b"<P")
    assert DOC.find("1. 사업의 개요".encode()) < first       # the business-section heading before the statements does not open it
    assert notes[-1] is False or notes[-1] == False          # the next section element closes the region


def test_marker_with_symbol_opens_region():
    doc = DOC.replace("<P>1. 사업의 개요</P>".encode(), "<P>▣연결재무제표 주석</P>".encode())
    starts, notes = dp._note_section_starts(doc)
    assert any(notes)


def test_switch_off():
    dp._R432C_LEGACY_ZONES = False
    try:
        assert not any(dp._note_section_starts(DOC)[1])
    finally:
        dp._R432C_LEGACY_ZONES = True


def test_gate_reaches_r427c_cell():
    out = dp.sanitize_dart_xml(DOC)
    assert b"25,500,000 &#10;4" in out


def test_table_with_marked_amount_cells_has_amount_rows():
    t = etree.fromstring("<TABLE><TR><TD>가</TD><TD>\ue001\ue001210,784</TD></TR><TR><TD>나</TD><TD>\ue0011,234</TD></TR></TABLE>")
    assert table_has_amount_rows(t, 2)
