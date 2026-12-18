"""R432 - legacy (2014) filings print the notes under 'XI. 재무제표 등' with no note section title; a paragraph holding
only '… 재무제표에 대한 주석' opens the note region, so the stacked-cell rules (R296/R304/R427) apply there
(플레이위드 20140527000071 consolidated table 28: '매입채무 및 기타채무&cr;차입금&cr;신주인수권부사채' | '&cr;72,271,335&cr;731,509&cr;3,220,633')."""
from __future__ import annotations

from fin2.extract.report_lines import extract_report_lines
from parser.xml import dart_xml_parser as P

STACK = ("<TR><TD>금융부채&cr; 매입채무 및 기타채무&cr; 차입금(금융리스포함)&cr; 신주인수권부사채</TD>"
         "<TD>&cr;72,271,335&cr;731,509&cr;3,220,633</TD><TD>&cr;72,271,335&cr;731,509&cr;3,220,633</TD></TR>\n")


def _doc(heading: str, section_title: str = "") -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P>1. 연결 재무상태표</P>
{heading}
<P>금융상품 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>장부금액</TD><TD>공정가치</TD></TR>
<TR><TD>현금</TD><TD>1,000</TD><TD>1,000</TD></TR>
{STACK}<TR><TD>합계</TD><TD>76,223,477</TD><TD>76,223,477</TD></TR>
</TABLE></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path, text):
    p = tmp_path / "n.xml"
    p.write_text(text, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000001",
                                 report_fiscal_year=2014, report_fiscal_period="Q1", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_heading_paragraph_opens_note_region_and_stack_is_split(tmp_path):
    rows = _rows(tmp_path, _doc("<P><SPAN USERMARK=\" B\">2. 연결 재무제표에 대한 주석&cr;</SPAN></P>"))
    got = {l.value_won for l in rows if l.col_index == 0}
    assert 731509000 in got and 3220633000 in got


def test_prose_mentioning_the_note_heading_is_not_a_region(tmp_path):
    rows = _rows(tmp_path, _doc("<P>재무제표에 대한 주석 참고.</P>"))
    assert 731509000 not in {l.value_won for l in rows}


def test_regex_variants():
    for t in ('<P>재무제표에 대한 주석</P>', '<SPAN>가. 연결재무제표에 대한 주석&cr;</SPAN>', '<SPAN>나. 연결재무제표 주석&cr;</SPAN>'):
        for enc in ("utf-8", "cp949"):
            assert P._LEGACY_NOTE_HEADING.search(t.encode(enc)), (t, enc)
    assert not P._LEGACY_NOTE_HEADING.search("<SPAN>주석 42</SPAN>".encode())


def test_section_title_with_note_word_keeps_the_old_regions():
    raw = "<SECTION-1><TITLE>3. 재무제표 주석</TITLE><P>재무제표에 대한 주석</P>".encode()
    pos, notes = P._note_section_starts(raw)
    assert notes == [True] and len(pos) == 1


def test_heading_in_angle_brackets_opens_note_region(tmp_path):
    """R432-b: '<연결재무제표에 대한 주석>' (프리엠스 20140515000436) opens the region as well."""
    rows = _rows(tmp_path, _doc("<P><SPAN USERMARK=\" 0XFF0000 B\"><연결재무제표에 대한 주석>&cr;</SPAN></P>"))
    got = {l.value_won for l in rows if l.col_index == 0}
    assert 731509000 in got and 3220633000 in got
    rows = _rows(tmp_path, _doc("<P><SPAN>&lt;개별재무제표에 대한 주석&gt;</SPAN></P>"))
    assert 731509000 in {l.value_won for l in rows if l.col_index == 0}


def test_printed_angle_bracket_word_in_label_does_not_block_the_split(tmp_path):
    """R432-b: '<상장주식>(주1)&cr; KB금융&cr; 현대건설' is printed text (프리엠스 20140515000436 note 11), not markup."""
    stack = ("<TR><TD><상장주식>(주1)&cr; KB금융(30,000주)&cr; 현대건설(10,000주)</TD>"
             "<TD>&cr;1,135,271&cr;639,906</TD><TD>&cr;1,117,500&cr;560,000</TD></TR>\n")
    text = _doc("<P><SPAN>2. 연결 재무제표에 대한 주석&cr;</SPAN></P>").replace(STACK, stack)
    got = {l.value_won for l in _rows(tmp_path, text) if l.col_index == 0}
    assert 1135271000 in got and 639906000 in got
