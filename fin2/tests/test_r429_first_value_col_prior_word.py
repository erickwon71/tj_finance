"""R429 - the header corner cell is empty and the FIRST value column header is only a prior-period word
('| 전기말 | 수준 1 | 수준 2 | 수준 3 |'): the word names the period of the whole table, so R411 drops every column
(before, only the word's own total column was dropped and the 수준 columns were stored as current)."""
from __future__ import annotations

from fin2.extract import report_lines as rl
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _tbl(first, others=("수준 1", "수준 2", "수준 3")):
    heads = "".join(f"<TH>{o}</TH>" for o in others)
    return (f"<TABLE><THEAD><TR><TH></TH><TH>{first}</TH>{heads}</TR></THEAD><TBODY>"
            "<TR><TD>매도가능금융자산</TD><TD>8,470,365</TD><TD>8,470,365</TD><TD>1,000</TD><TD>2,000</TD></TR>"
            "</TBODY></TABLE>\n")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000005", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note" and l.label_raw == "매도가능금융자산"]


def test_first_value_column_prior_word_drops_the_whole_table(tmp_path):
    rows = _rows(tmp_path, "<P>(2) 수준별</P>" + _tbl("당분기말") + _tbl("전기말"))
    assert len(rows) == 4                      # only the current table's four columns


def test_roll_forward_header_is_untouched(tmp_path):
    rows = _rows(tmp_path, "<P>(2) 변동</P>" + _tbl("전기말", ("증가", "감소", "당기말")))
    assert any((l.col_label or "").endswith("당기말") for l in rows)


def test_switch_off_keeps_the_old_reading(tmp_path):
    rl._R429_FIRST_VALUE_COL_PRIOR_WORD = False
    try:
        rows = _rows(tmp_path, "<P>(2) 수준별</P>" + _tbl("당분기말") + _tbl("전기말"))
    finally:
        rl._R429_FIRST_VALUE_COL_PRIOR_WORD = True
    assert len(rows) > 4
