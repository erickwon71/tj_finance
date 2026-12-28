"""R465 (2026-12-28): a prior fiscal term that ends the text above a note table ('제19(전)기말', '② 제 50(전) 기 3분기') is a prior caption.

KPX홀딩스 20251114002002 consolidated tables 19 / 25: the caption is a one-row table '제19(전)기말 | (단위: 원)' above the data table.
Run: pytest fin2/tests/test_r465_caption_fiscal_term.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


def _word(paragraph: str, current=20):
    root = etree.fromstring(f"<R><P>{paragraph}</P><TABLE><TR><TD>x</TD></TR></TABLE></R>")
    return rl._prior_caption_term(root.find("TABLE"), lambda: current)


@pytest.mark.parametrize("text", [
    "제19(전)기말 (단위: 원)", "제19(전)3분기 (단위: 원)", "② 제 19(전) 기 3분기", "가. 제19(전)기말", "② 제19(전)기 기말", "&lt;제19(전)기 1분기&gt;",
    "2) 제 19(전) 3분기", "2) 제19(전)반기", "2)제19(전)분기", "② 제 18(전전) 기", "② 제 19(전) 기 1/4분기", "③ 제 19(전) 기초",
    "&lt;제 19(전) 기 3개월&gt;", "② 제 19(전) 기 3분기(누적)", "② 제 19(전) 기말(감사받은 재무제표)", "(ii) 제19(전)기 기말", "(2)-2. 제19(전)기",
    "ⓑ 제 19 (전) 분기", "(b) 제 19(전) 기", "내역은 다음과 같습니다.② 제 19(전) 기말", "내역은 다음과 같습니다. 제19(전)기말",
    "&lt;제19(전)기말(단위:천원)&gt;", "③ 제 1 9(전) 기 말",
])
def test_prior_term_captions(text):
    assert _word(text) == "전기"


@pytest.mark.parametrize("text", [
    "가. 제20(당)기말", "① 제 20(당) 기 3/4분기와 제 19(전) 기 3/4분기", "② 제 19(전) 기말 및 1분기", "② 제 19(전) 기 및 제 19(전) 기 반기",
    "② 제 19(전) 기① 금융자산", "제20(당)기말 (제19(전)기말)", "금액은 제19(전)기말", "제19(전)기말 현재 담보로 제공되어 있습니다", "② 제 19 기말", "",
])
def test_not_a_prior_term_caption(text):
    assert _word(text) is None


def test_term_number_guard():
    assert _word("1) 제 20(전) 반기") is None               # the current period misprinted as '(전)' (as 20221114002055 consolidated table 152)
    assert _word("1) 제 20(전) 반기", current=None) == "전기"


def _table(a, b):
    return ("<TABLE><TR><TH>회사명</TH><TH>자산총계</TH><TH>부채총계</TH></TR>"
            f"<TR><TD>가나</TD><TD>{a}</TD><TD>{b}</TD></TR><TR><TD>다라</TD><TD>{a}</TD><TD>{b}</TD></TR></TABLE>")


def _caption(text):
    return f"<TABLE><TR><TD>{text}</TD><TD>(단위: 원)</TD></TR></TABLE>"


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000009", corp_code="99000009",
                                    report_fiscal_year=2025, report_fiscal_period="Q3", include_notes=True)
    return sorted({l.value_won for l in lines if l.statement == "note" and l.value_won})


BODY = _caption("제20(당)3분기말") + _table("5,555", "6,666") + _caption("제19(전)기말") + _table("1,111", "2,222")


def test_caption_table_drops_the_prior_table(tmp_path):
    assert _values(tmp_path, BODY) == [5555, 6666]


def test_switch_off_restores_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R465_CAPTION_FISCAL_TERM", False)
    assert _values(tmp_path, BODY) == [1111, 2222, 5555, 6666]


def test_current_number_is_read_from_the_captions(tmp_path):
    # no header names a term; '제20(전)' is the filing's own number, so the table stays as before
    assert _values(tmp_path, BODY.replace("제19(전)기말", "제20(전)기말")) == [1111, 2222, 5555, 6666]


def test_header_that_names_the_current_period_decides(tmp_path):
    body = _caption("제20(당)3분기말") + _table("5,555", "6,666") + _caption("제19(전)기말") + _table("1,111", "2,222").replace("자산총계", "당분기")
    assert 1111 in _values(tmp_path, body)
