"""R440 (2026-12-20): a numbered/bracketed prior-period caption that ENDS the paragraph above a note table makes it a prior table.

플레이위드 20140527000071 table 34 is the '나. 전기' table of a '가. 당분기' / '나. 전기' pair whose headers print no period word,
so it was stored as current. Run: pytest fin2/tests/test_r440_prior_caption_line.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402


def _word(paragraph: str):
    root = etree.fromstring(f"<R><P>{paragraph}</P><TABLE><TR><TD>x</TD></TR></TABLE></R>")
    return rl._prior_caption_word(root.find("TABLE"))


@pytest.mark.parametrize("text,word", [
    ("나. 전기", "전기"), ("② 전분기", "전분기"), ("(전기)", "전기"), ("(2) 전기말", "전기말"), ("- 전기말", "전기말"),
    ("1) 전분기 (단위: 천원)", "전분기"), ("(2) 제 63(전) 기 반기", "전반기"), ("제 5(전) 기", "전기"),
    ("대손충당금의 변동내역은 다음과 같습니다.나. 전기", "전기"), ("… 같습니다.&lt;전분기&gt;", "전분기"),
    ("② 전 분 기", "전분기"), ("(전년동기)", "전년동기"),
])
def test_prior_captions(text, word):
    assert _word(text) == word


@pytest.mark.parametrize("text", [
    "가. 당분기", "① 당분기", "(당기)", "전기말 현재 채무를 위하여 담보로 제공되어 있습니다", "당분기와 전기", "(1) 당기말과 전기말",
    "금액은 전기", "", "전기말", "나. 전기 대비 증감",
])
def test_not_prior_captions(text):
    assert _word(text) is None


def _xml(body: str) -> str:
    unit = "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
    return ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
            f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>")


PAIR = ("<P>(2) 당분기와 전기 중 변동내역은 다음과 같습니다.&cr;&cr;가. 당분기</P>" + "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
        "<TABLE><TR><TH>구 분</TH><TH>기 초</TH><TH>증가</TH><TH>기 말</TH></TR>"
        "<TR><TD>매출채권</TD><TD>1,111</TD><TD>2,222</TD><TD>3,333</TD></TR>"
        "<TR><TD>합 계</TD><TD>4,444</TD><TD>5,555</TD><TD>6,666</TD></TR></TABLE>"
        "<P>&cr;나. 전기</P>" + "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
        "<TABLE><TR><TH>구 분</TH><TH>기 초</TH><TH>증가</TH><TH>기 말</TH></TR>"
        "<TR><TD>매출채권</TD><TD>7,111</TD><TD>8,222</TD><TD>9,333</TD></TR>"
        "<TR><TD>합 계</TD><TD>7,444</TD><TD>8,555</TD><TD>9,666</TD></TR></TABLE>")


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(_xml(body), encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000004", corp_code="99000004",
                                 report_fiscal_year=2014, report_fiscal_period="Q1", include_notes=True)
    return sorted(l.value_won for l in lines if l.statement == "note" and l.value_won is not None)


def test_prior_table_of_a_pair_is_not_loaded(tmp_path):
    got = _values(tmp_path, PAIR)
    assert 3_333_000 in got and 6_666_000 in got
    assert not any(v in got for v in (7_111_000, 8_222_000, 9_333_000, 9_666_000))


def test_switch_off_loads_both_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R440_PRIOR_CAPTION_LINE", False)
    got = _values(tmp_path, PAIR)
    assert 3_333_000 in got and 9_333_000 in got


def test_header_that_names_a_period_is_judged_by_the_header(tmp_path):
    body = ("<P>나. 전기</P><TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
            "<TABLE><TR><TH>구 분</TH><TH>당기</TH><TH>전기</TH></TR>"
            "<TR><TD>매출채권</TD><TD>1,111</TD><TD>2,222</TD></TR>"
            "<TR><TD>합 계</TD><TD>3,333</TD><TD>4,444</TD></TR></TABLE>")
    got = _values(tmp_path, body)
    assert 1_111_000 in got and 3_333_000 in got        # the current column stays; the 전기 column is dropped by R411 as before
    assert 2_222_000 not in got


def test_current_caption_changes_nothing(tmp_path):
    body = PAIR.split("<P>&cr;나. 전기</P>")[0]
    got = _values(tmp_path, body)
    assert 1_111_000 in got and 6_666_000 in got
