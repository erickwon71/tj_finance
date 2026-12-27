"""R457 - a prior-period banner printed as ONE cell over the full table width names the rows below it, not the columns: the rows under the
later current banner do not carry it in their column label (엠브레인 20220512000954 consolidated table 14)."""
from __future__ import annotations

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines
from parser.xml.table_extractor import GridCell

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _row(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def _full(text):
    return f'<TR><TD COLSPAN="3">{text}</TD></TR>'


def _rows(tmp_path, *trs):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + "<P>(2) 변동 내역</P><TABLE>" + "".join(trs) + "</TABLE>\n" + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000009", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [(l.row_order, l.col_index, l.label_raw, l.value_won, l.col_label) for l in lines if l.statement == "note"]


def _table(prior, current, head=("구 분", "차량운반구", "비품")):
    return [_full("(단위 : 원)"), _row(*head), _full(prior), _row("기초금액", "1,111,000", "1,112,000"),
            _full(current), _row("기초금액", "2,221,000", "2,222,000"), _row("취득", "3,331,000", "3,332,000")]


@pytest.mark.parametrize("prior,current,lead", [
    ("전기", "당분기", "당분기"), ("전기말:", "당기말:", "당기말:"), ("[전기]", "[당기]", "당기"), ("&lt;전기&gt;", "&lt;당기&gt;", "당기")])
def test_current_rows_do_not_carry_the_prior_banner(tmp_path, prior, current, lead):
    rows = _rows(tmp_path, *_table(prior, current))
    assert {r[3] for r in rows} == {2221000, 2222000, 3331000, 3332000}
    assert {r[4] for r in rows} == {f"{lead}>(단위 : 원)>차량운반구", f"{lead}>(단위 : 원)>비품"}


def test_only_the_label_changes(tmp_path, monkeypatch):
    on = _rows(tmp_path, *_table("전기", "당분기"))
    monkeypatch.setattr(ns, "_R457_FULL_WIDTH_BANNER_IS_NO_COLUMN", False)
    off = _rows(tmp_path, *_table("전기", "당분기"))
    assert [r[:4] for r in on] == [r[:4] for r in off]
    assert {r[4] for r in off} == {"당분기>(단위 : 원)>차량운반구>전기", "당분기>(단위 : 원)>비품>전기"}


def test_a_real_prior_column_keeps_its_name_and_is_not_loaded(tmp_path):
    # rows below the current banner only: how the prior block of such a table is read is not this rule
    rows = [r for r in _rows(tmp_path, *_table("전기", "당기", head=("구 분", "당기", "전기"))) if r[0] >= 2]
    assert {(r[3], r[4]) for r in rows} == {(2221000, "(단위 : 원)>당기"), (3331000, "(단위 : 원)>당기")}


def test_a_table_with_the_prior_banner_only_stays_prior(tmp_path):
    assert _rows(tmp_path, _full("(단위 : 원)"), _row("구 분", "차량운반구", "비품"), _full("전기"),
                 _row("기초금액", "1,111,000", "1,112,000")) == []


@pytest.mark.parametrize("text,colspan,width,want", [
    ("전기", 3, 3, True), ("전 기 말", 3, 3, True), ("전기", 2, 3, False), ("당기", 3, 3, False), ("전기요금", 3, 3, False), ("전기", 1, 1, False)])
def test_banner_shape(text, colspan, width, want):
    assert ns.is_full_width_prior_banner([GridCell(text, 2, 0, colspan, 1, False)], width) is want
