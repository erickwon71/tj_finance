"""R427-d: a stacked cell whose first line is an amount and whose later lines are ALL small counts with a unit
('28,100,000 &cr;4매&cr;2대', 합계 row of 20151116001316 table 81) keeps its row: first-line amount read, print in value_raw."""
from __future__ import annotations

import fin2.extract.report_lines as rl
import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines, split_amount_with_tail

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>담보제공자산 (단위: 원)</P>
<TABLE>
<TR><TD>구분</TD><TD>금액</TD><TD>설명</TD></TR>
"""
TAIL = "</TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"
ROW = "<TR><TD>합계</TD><TD>{c}</TD><TD>1,000</TD></TR>\n"


def _rows(tmp_path, cell):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + ROW.format(c=cell) + TAIL, encoding="utf-8")
    ls = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000001",
                              report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in ls if l.statement == "note" and l.label_raw.strip() == "합계" and l.col_index == 0]


def test_split_amount_reads_first_line_when_all_later_lines_are_counts():
    assert split_amount_with_tail("28,100,000\n4매2대") == "28,100,000"
    assert split_amount_with_tail("28,100,000\n4매\n2대") == "28,100,000"
    assert split_amount_with_tail("28,100,000\n4매") == "28,100,000"          # R427-c as before


def test_other_tails_stay_rejected():
    assert split_amount_with_tail("28,100,000\n4매 설명") is None
    assert split_amount_with_tail("28,100,000\n매 2대") is None


def test_row_is_kept_with_print(tmp_path):
    rows = _rows(tmp_path, "28,100,000 &cr;4매&cr;2대")
    assert rows and "4매" in rows[0].value_raw and "2대" in rows[0].value_raw


def test_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_R427D_MULTI_COUNT_TAIL", False)
    monkeypatch.setattr(rl, "_R427D_MULTI_COUNT_TAIL", False)
    assert not _rows(tmp_path, "28,100,000 &cr;4매&cr;2대")
