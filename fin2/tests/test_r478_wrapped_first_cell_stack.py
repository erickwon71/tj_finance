"""R478 + R432-d (2026-12-29) - 우진플라임 20140530000185 table 129: '제23기&cr;1분기' | five names | five values per cell. The first cell
is wrapped over two lines, so R296-c left the row alone and '776&cr;6&cr;1&cr;231&cr;10' was glued into 7,766,123,110 (x 백만원).
R432-d: the marker-less note region opens inside the section of the statements, with any note number 1..10."""
from __future__ import annotations

import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>대손충당금 설정내역 (단위: 백만원)</P>
<TABLE>
<TR><TD>구분</TD><TD>계정과목</TD><TD>채권총액</TD><TD>대손충당금</TD></TR>
"""
TAIL = """<TR><TD>합계</TD><TD></TD><TD>62,868</TD><TD>1,025</TD></TR>
</TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"""
ROW = ("<TR><TD>제23기&cr;1분기</TD><TD>매출채권&cr;미수금&cr;선급금&cr;장기성매출채권&cr;보증금</TD>"
       "<TD>54,696&cr;2,039&cr;5,187&cr;583&cr;363</TD><TD>776&cr;6&cr;1&cr;231&cr;10</TD></TR>\n")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000001", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_wrapped_first_cell_row_is_split_by_line(tmp_path):
    vals = {(l.label_raw.split(">")[-1], l.value_won) for l in _rows(tmp_path, ROW) if l.label_raw.startswith("제23기")}
    for name, gross, loss in (("매출채권", 54696, 776), ("미수금", 2039, 6), ("선급금", 5187, 1),
                              ("장기성매출채권", 583, 231), ("보증금", 363, 10)):
        assert (name, gross * 10**6) in vals and (name, loss * 10**6) in vals


def test_switch_off_glues_the_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_R478_WRAPPED_FIRST_CELL", False)
    assert any(l.value_won == 7766123110 * 10**6 for l in _rows(tmp_path, ROW))


def test_amount_in_first_cell_or_unequal_stacks_are_left_alone():
    def marked(row):
        return dp._R296_MARK in dp._mark_stacked_rows((HEAD + row + TAIL).encode())
    assert marked(ROW)
    assert not marked(ROW.replace("제23기&cr;1분기", "제23기&cr;1,234"))
    assert not marked("<TR><TD>제23기&cr;1분기</TD><TD>가&cr;나&cr;다</TD><TD>1&cr;2</TD></TR>")


LEGACY = """<DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<TABLE><TR><TD>현금흐름표</TD></TR></TABLE>
<P>2. 유의적인 회계정책</P><TABLE><TR><TD>가</TD></TR></TABLE></SECTION-1>
<SECTION-1><TITLE>XII. 부속명세서</TITLE><P>1. 해당사항 없음</P></SECTION-1></BODY></DOCUMENT>""".encode()


def _first_note(doc):
    return next((s for s, n in zip(*dp._note_section_starts(doc)) if n), None)


def test_opener_stays_in_the_statement_section(monkeypatch):
    assert LEGACY[_first_note(LEGACY):].startswith("<P>2. 유의적인".encode())
    assert _first_note(LEGACY.replace("<P>2. 유의적인 회계정책</P>".encode(), b"")) is None
    monkeypatch.setattr(dp, "_R432D_OPENER_IN_SECTION", False)
    assert LEGACY[_first_note(LEGACY):].startswith("<P>1. 해당사항".encode())
