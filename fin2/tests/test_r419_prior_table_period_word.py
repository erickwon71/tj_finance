"""R419 - a prior-period note table whose period word sits outside the value-column cells.
(a) the header corner cell prints only the word ('전기 | 개발비 | ...');
(b) the line right above the table is only the word ('- 전기', then a unit declaration table).
The word leads the column path, so R411 drops the table; before, it was stored as current."""
from __future__ import annotations

from fin2.extract import report_lines as rl
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _tbl(corner):
    return (f"<TABLE><TR><TD>{corner}</TD><TD>개발비</TD><TD>회원권</TD></TR>"
            "<TR><TD>기초</TD><TD>33,173</TD><TD>166,826</TD></TR>"
            "<TR><TD>당기말</TD><TD>1,000</TD><TD>2,000</TD></TR></TABLE>\n")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000004", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note" and l.label_raw == "기초"]


def test_corner_prior_word_drops_the_prior_table(tmp_path):
    rows = _rows(tmp_path, "<P>(2) 변동 내역</P>" + _tbl("당기") + _tbl("전기"))

    assert all(not (l.col_label or "").startswith("전기") for l in rows)
    assert len(rows) == 2                      # only the '당기' table (two value columns) is kept


def test_line_above_the_table_drops_the_prior_table(tmp_path):
    body = ("<P>(2) 변동 내역</P><P>- 당기</P><TABLE><TR><TD>(단위: 천원)</TD></TR></TABLE>" + _tbl("구분")
            + "<P>- 전기</P><TABLE><TR><TD>(단위: 천원)</TD></TR></TABLE>" + _tbl("구분"))
    rows = _rows(tmp_path, body)
    assert len(rows) == 2


def test_switch_off_keeps_the_old_reading(tmp_path):
    rl._R419_CORNER_PRIOR_WORD = False
    try:
        rows = _rows(tmp_path, "<P>(2) 변동 내역</P>" + _tbl("당기") + _tbl("전기"))
    finally:
        rl._R419_CORNER_PRIOR_WORD = True
    assert len(rows) == 4


def test_helpers():
    assert rl._CORNER_PRIOR.match("전기") and rl._CORNER_PRIOR.match("전분기") and not rl._CORNER_PRIOR.match("전기손익")
    assert rl._PRIOR_LEAD_LINE.match("- 전기 (단위: 천원)") and rl._PRIOR_LEAD_LINE.match("전기")
    assert not rl._PRIOR_LEAD_LINE.match("전기 대비 증가")
