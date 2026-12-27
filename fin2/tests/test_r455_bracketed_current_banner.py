"""R455 - a bracketed current banner row ('<당기>') ends the '<전기>' banner above it, so the current rows of the table are loaded."""
from __future__ import annotations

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


def _table(*rows, head=("구분", "자본금", "주식발행초과금")):
    return "<P>(2) 변동 내역</P><P>(단위: 원)</P><TABLE>" + _row(*head) + "".join(rows) + "</TABLE>\n"


def _lines(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note" and l.value_won is not None]


def _vals(tmp_path, body):
    return {l.value_won for l in _lines(tmp_path, body)}


# the shape of 20220318000527 consolidated table 121
def _aluko(prior="&lt;전기&gt;", current="&lt;당기&gt;"):
    return _table(_row(prior), _row("기초", "1,111,000", "1,112,000"), _row("전환", "2,221,000", "2,222,000"),
                  _row("전기말", "3,331,000", "3,332,000"),
                  _row(current), _row("기초", "3,341,000", "3,342,000"), _row("전환", "4,441,000", "4,442,000"),
                  _row("당기말", "5,551,000", "5,552,000"))


CURRENT = {3341000, 3342000, 4441000, 4442000, 5551000, 5552000}


@pytest.mark.parametrize("prior,current", [
    ("&lt;전기&gt;", "&lt;당기&gt;"), ("[전기]", "[당기]"), ("(전기)", "(당기)"), ("전기", "&lt;당기&gt;"), ("&lt;전기&gt;", "당기")])
def test_current_block_after_a_prior_block_is_loaded(tmp_path, prior, current):
    lines = _lines(tmp_path, _aluko(prior, current))
    assert {l.value_won for l in lines} == CURRENT
    assert {l.col_label for l in lines} == {"당기>자본금", "당기>주식발행초과금"}        # as with an unbracketed '당기' row


def test_switch_off_is_the_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R455_BRACKETED_CURRENT_BANNER", False)
    assert _vals(tmp_path, _aluko()) == set()


def test_current_block_first_keeps_its_labels(tmp_path):
    body = _table(_row("&lt;당기&gt;"), _row("기초", "1,111,000", "1,112,000"),
                  _row("&lt;전기&gt;"), _row("기초", "2,221,000", "2,222,000"))
    lines = _lines(tmp_path, body)
    assert {l.value_won for l in lines} == {1111000, 1112000}
    assert {l.col_label for l in lines} == {"자본금", "주식발행초과금"}


def test_prior_column_stays_prior_below_the_current_banner(tmp_path):
    # the header names both periods: the row banner makes no prior column current
    body = _table(_row("&lt;전기말&gt;"), _row("취득원가", "1,111,000", "1,112,000"),
                  _row("&lt;당기말&gt;"), _row("취득원가", "2,221,000", "2,222,000"), head=("구분", "당기", "전기"))
    assert _vals(tmp_path, body) == {2221000}


def test_full_width_prior_banner_swallowed_by_the_header(tmp_path):
    body = ("<P>(단위: 원)</P><TABLE>" + _row("구분", "자본금", "주식발행초과금")
            + '<TR><TD COLSPAN="3">&lt;전기&gt;</TD></TR>' + _row("기초", "1,111,000", "1,112,000")
            + '<TR><TD COLSPAN="3">&lt;당기&gt;</TD></TR>' + _row("기초", "2,221,000", "2,222,000") + "</TABLE>\n")
    assert _vals(tmp_path, body) == {2221000, 2222000}


@pytest.mark.parametrize("label,amounts,want", [
    ("<당기>", ["", ""], "당기"), ("< 당 기 말 >", [], "당기말"), ("[당반기]", [], "당반기"), ("(당기):", [], "당기"),
    ("<당기> 자본금", [], "당기"), ("<당기 변동액>", [], "당기변동액"),
    ("<당기>", ["1,000"], None), ("당기", [], None), ("<당기손익>", [], None), ("(당기손익인식)", [], None),
    ("<전기>", [], None), ("제 12(당) 기", [], None), ("", [], None), (None, None, None)])
def test_bracketed_current_banner_is_narrow(label, amounts, want):
    assert ns.bracketed_current_banner(label, amounts) == want


def test_bracketed_current_opening_closes_the_row_block():
    assert ns.closes_prior_block("<당기초>", []) is True
