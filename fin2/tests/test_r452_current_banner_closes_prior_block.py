"""R452 - a current period banner row ('당기 변동액', '당기초') closes the prior row block that '전기말' opened (R411-c)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _row(label, a="", b=""):
    return f"<TR><TD>{label}</TD><TD>{a}</TD><TD>{b}</TD></TR>"


def _table(*rows):
    return "<P>(2) 변동 내역</P><P>(단위: 원)</P><TABLE>" + _row("구분", "토지", "건물") + "".join(rows) + "</TABLE>\n"


# the shape of 20150331003731 separate table 30: the banner word is broken over two lines in its cell
MISTO = _table(_row("전기초"), _row("취득원가", "1,111,000", "1,112,000"),
               _row("전기\n변동액"), _row("감가상각비", "(2,221,000)", "(2,222,000)"),
               _row("전기말"), _row("취득원가", "3,331,000", "3,332,000"),
               _row("당기\n변동액"), _row("감가상각비", "(4,441,000)", "(4,442,000)"),
               _row("당기\n말"), _row("취득원가", "5,551,000", "5,552,000"))


def _vals(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note" and l.value_won is not None}


def test_current_movements_after_the_prior_end_block_are_loaded(tmp_path):
    assert _vals(tmp_path, MISTO) == {-4441000, -4442000, 5551000, 5552000}      # no prior row comes in


def test_switch_off_is_the_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R452_CURRENT_BANNER_CLOSES_BLOCK", False)
    assert _vals(tmp_path, MISTO) == {5551000, 5552000}


def test_current_opening_banner_closes_the_block(tmp_path):
    # the shape of 20260814002251 consolidated table 109
    body = _table(_row("전기말", "1,111,000", "1,112,000"), _row("당기초"),
                  _row("유상증자", "2,221,000", "2,222,000"), _row("당반기말", "3,331,000", "3,332,000"))
    assert _vals(tmp_path, body) == {2221000, 2222000, 3331000, 3332000}


def test_profit_or_loss_item_row_does_not_close_the_block(tmp_path):
    body = _table(_row("전기말"), _row("취득원가", "3,331,000", "3,332,000"),
                  _row("당기손익"), _row("평가이익", "1,111,000", "1,112,000"),
                  _row("당기말"), _row("평가이익", "2,221,000", "2,222,000"))
    assert _vals(tmp_path, body) == {2221000, 2222000}


@pytest.mark.parametrize("label,amounts,want", [
    ("당기 변동액", ["", ""], True), ("당분기 신규계상액", [], True), ("당기초:", [], True), ("당1분기", [], True),
    ("당기 변동액", ["1,000"], False), ("전기 변동액", [], False), ("당기손익", [], False), ("당기손익인식", [], False),
    ("변동액", [], False)])
def test_closes_prior_block(label, amounts, want):
    assert ns.closes_prior_block(label, amounts) is want


def test_movement_table_test_does_not_count_the_banner():
    # R421: '전기말' first row, '당기말' last row = a current-period movement table, only the opening row is prior
    lines = [SimpleNamespace(statement="note", basis="separate", table_seq=1, row_order=i, label_raw=t)
             for i, t in ((0, "전기말"), (1, "회계정책 변경"), (3, "손상차손"), (4, "당기말"))]
    marks = [("separate", 1, 2, ns.BANNER_CLOSE_MARK)]
    assert ns.prior_row_block_keys(lines, marks) == {("separate", 1, 0)}
