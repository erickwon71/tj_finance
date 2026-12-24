"""R296-c - a row with a ONE-line first cell whose last cells are stacked: a name cell ('기초자산 가격&cr;행사가격&cr;측정기간')
and value cells with the same number of lines ('21,514원&cr;19,166원&cr;1,124회'), 20200330004599 table 36. Each printed
value line becomes its own row 'label>name'; header words with a digit ('제1039호에 따른') are never marked."""
from __future__ import annotations

import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>공정가치 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>공정가치</TD><TD>투입변수</TD><TD>투입변수 값</TD></TR>
"""
TAIL = """</TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"""
ROW = ("<TR><TD>전환권</TD><TD>17,849</TD><TD>기초자산 가격&cr;기초자산 변동성&cr;행사가격&cr;측정기간</TD>"
       "<TD>21,514원&cr;56.12%&cr;19,166원&cr;1,124회</TD></TR>\n")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000001", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_stacked_name_and_value_cells_split_by_line(tmp_path):
    got = {(l.label_raw.strip(), l.col_index): l.value_won for l in _rows(tmp_path, ROW)}
    assert got[("전환권>기초자산 가격", 2)] == 21514
    assert got[("전환권>행사가격", 2)] == 19166
    assert got[("전환권", 0)] == 17849000


def test_switch_off_keeps_the_glued_cell(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_R296C_STACKED_VALUE_CELLS", False)
    assert not any("기초자산 가격" in l.label_raw for l in _rows(tmp_path, ROW))


def test_header_words_with_digits_are_not_marked():
    tr = ("<SECTION-1><TITLE>주석</TITLE><TR><TD>구분</TD><TD>기업회계기준서&cr;제1039호에 따른&cr;장부금액</TD>"
          "<TD>금융자산&cr;금융부채&cr;합계</TD></TR>").encode("utf-8")
    assert dp._R296_MARK not in dp._mark_stacked_rows(tr)


def test_shorter_two_line_text_cell_does_not_block_the_split(tmp_path):
    row = ("<TR><TD>전환권</TD><TD>17,849</TD><TD>모형명&cr;(영문 설명)</TD>"
           "<TD>기초자산 가격&cr;기초자산 변동성&cr;행사가격</TD><TD>21,514원&cr;56.12%&cr;19,166원</TD></TR>\n")
    got = {(l.label_raw.strip(), l.col_index): l.value_won for l in _rows(tmp_path, row)}
    assert got[("전환권>기초자산 가격", 3)] == 21514 and got[("전환권>행사가격", 3)] == 19166
