"""R494 - a bracketed full-width prior row swallowed as the last header row opens a prior block to the end of the table
(상상인 20250318000765 separate table 88: '<전 기>' under a '당 기 | 미 래' column split)."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>5. 재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _row(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def _full(text):
    return f'<TR><TD COLSPAN="3">{text}</TD></TR>'


def _values(tmp_path, *trs):
    head = ['<TR><TD ROWSPAN="2">영업부문</TD><TD COLSPAN="2">공사손익 변동효과</TD></TR>', _row("당 기", "미 래")]
    p = tmp_path / "n.xml"
    p.write_text(HEAD + "<P>(4) 추정의 변경 (단위: 천원)</P><TABLE>" + "".join(head + list(trs)) + "</TABLE>\n" + TAIL,
                 encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000009", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note"}


MARK = _full("&lt;전 기&gt;")
ROWS = [_row("공사매출", "322,171", "1,449,844")]


def test_the_prior_only_table_is_not_loaded(tmp_path):
    assert _values(tmp_path, MARK, *ROWS) == set()


def test_switch_off_loads_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R494_CLOSING_BRACKETED_PRIOR_BLOCK", False)
    assert 322171000 in _values(tmp_path, MARK, *ROWS)


def test_unbracketed_word_is_left_alone(tmp_path):
    assert 322171000 in _values(tmp_path, _full("전기말"), *ROWS)


def test_a_current_row_below_withdraws_the_reading(tmp_path):
    got = _values(tmp_path, MARK, *ROWS, _row("당기말 잔액", "248,531", "1,451,121"))
    assert {322171000, 248531000} <= got
