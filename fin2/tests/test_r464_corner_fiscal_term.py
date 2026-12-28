"""R464 (2026-12-28): '제37(전)기' in the header corner names the prior period of the whole table.

20180515001728 consolidated table 17 ('제37(전)기 | 3개월 미만 | ...'), 20220816002032 consolidated table 84 ('제23(전)기 반기 | 상품매출 | ...').
Run: pytest fin2/tests/test_r464_corner_fiscal_term.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402

UNIT = "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"


def _row(*cells, tag="TD"):
    return "<TR>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</TR>"


def _table(*head, a="1,111", b="2,222", extra=""):
    n = len(head) - 2
    return (UNIT + "<TABLE>" + _row(*head, tag="TH") + _row("차입금", *["-"] * n, a) + extra + _row("합 계", *["-"] * n, b) + "</TABLE>")


CURRENT = _table("제38(당)분기", "3개월 미만", "합계", a="5,555", b="6,666")          # names the filing's current term, 38


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000008", corp_code="99000008",
                                    report_fiscal_year=2018, report_fiscal_period="Q1", include_notes=True)
    return sorted(l.value_won // 1000 for l in lines if l.statement == "note" and l.value_won)


@pytest.mark.parametrize("corner", [
    "제37(전)기", "제 37 (전) 기", "제37(전)기 반기", "제37(전)기 1분기", "제37(전)기말", "제37기(전기)", "제37(전)분기", "제36(전전)기", "(전) 1분기",
    "&lt;제37(전)기&gt;",
])
def test_corner_term_drops_the_prior_table(tmp_path, corner):
    assert _values(tmp_path, CURRENT + _table(corner, "3개월 미만", "합계")) == [5555, 6666]


def test_switch_off_restores_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R464_CORNER_FISCAL_TERM", False)
    assert _values(tmp_path, CURRENT + _table("제37(전)기", "3개월 미만", "합계")) == [1111, 2222, 5555, 6666]


def test_category_and_headerless_columns_follow_the_corner(tmp_path):
    assert _values(tmp_path, CURRENT + _table("제37(전)기", "기초금액", "당기손익반영", "")) == [5555, 6666]


def test_stub_headers_and_blank_corner(tmp_path):
    stubs = UNIT + "<TABLE>" + _row("제37(전)기", "회사명", "기초", tag="TH") + _row("종속", "가나", "1,111") + _row("공동", "다라", "2,222") + "</TABLE>"
    blank = UNIT + "<TABLE>" + _row("", "제37(전)기말", "수준 1", "수준 2", tag="TH") + _row("주식", "1,111", "2,222", "3,333") + "</TABLE>"
    assert _values(tmp_path, CURRENT + stubs) == [5555, 6666]
    assert _values(tmp_path, CURRENT + blank) == [5555, 6666]


@pytest.mark.parametrize("head", [
    ("제38(당)분기", "3개월 미만", "합계"),            # the current table
    ("제37(전)기", "증가", "제38(당)분기"),            # the header names the current term itself
    ("제37(전)기", "증가", "당분기말"),
    ("제38(전)분기", "3개월 미만", "합계"),            # the current term misprinted as '(전)' (38 is the filing's own number)
    ("제37기", "3개월 미만", "합계"),                  # no word in brackets
    ("제37(전)기 대비 증감", "3개월 미만", "합계"),    # more than the term
])
def test_other_corners_are_kept(tmp_path, head):
    assert _values(tmp_path, CURRENT + _table(*head)) == [1111, 2222, 5555, 6666]


def test_second_header_of_the_current_period_keeps_the_table(tmp_path):
    second = _row("제38(당)분기", "3개월 미만", "합계") + _row("차입금", "-", "7,777")
    assert 7777 in _values(tmp_path, _table("제37(전)기", "3개월 미만", "합계", extra=second))
