"""R520 (2027-01-01): a prior-period caption closed by a dash or a footnote mark ('- 전분기 -', '전기말--', '② 전기(*)') is a caption.

이노인스트루먼트 20230515000576 separate table 95 is headed '전분기 - (단위: 천원)' and was stored as current.
Run: pytest fin2/tests/test_r520_caption_closing_mark.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402

PRIOR = ["- 전분기 -", "전기말 -", "전기말--", "전기-", "(2) 전기말 -", "나. 전 분 기 -", "② 전기말(*)", "전기말 및 전분기 -", "&lt;전기 -&gt;",
         "다음과 같습니다.전기말 -", "② 제 50(전) 기 3분기 -", "전분기 \u2013"]
KEPT = ["- 당분기 -", "당기말 -", "당분기말과 전기말 -", "당분기와 전분기 -", "합계 10 전기 - - - -", "전기 대비 -", "금액은 전기 -",
        "제 51(당) 기와 제 50(전) 기 -"]


def _values(tmp_path, caption: str, header: str = "<TH>기 초</TH><TH>증가</TH><TH>기 말</TH>"):
    unit = "<TR><TD>{}</TD><TD>(단위: 천원)</TD></TR>"
    table = "<TABLE>" + unit + "</TABLE><TABLE><TR><TH>구 분</TH>{}</TR><TR><TD>{}</TD><TD>{}</TD><TD>{}</TD><TD>{}</TD></TR></TABLE>"
    body = (table.format("당분기 -", header, "매출채권", "1,111", "2,222", "3,333")
            + table.format(caption, header, "매출채권", "7,111", "8,222", "9,333"))
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000004", corp_code="99000004",
                                 report_fiscal_year=2023, report_fiscal_period="Q1", include_notes=True)
    return sorted(l.value_won for l in lines if l.statement == "note" and l.value_won is not None)


CURRENT = [1_111_000, 2_222_000, 3_333_000]
BOTH = CURRENT + [7_111_000, 8_222_000, 9_333_000]


@pytest.mark.parametrize("caption", PRIOR)
def test_prior_table_is_not_loaded(tmp_path, caption):
    assert _values(tmp_path, caption) == CURRENT


@pytest.mark.parametrize("caption", KEPT)
def test_other_captions_keep_the_table(tmp_path, caption):
    assert _values(tmp_path, caption) == BOTH


def test_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R520_CAPTION_CLOSING_MARK", False)
    assert _values(tmp_path, "전분기 -") == BOTH


def test_header_naming_the_current_period_still_decides(tmp_path, monkeypatch):
    # R536 reads '당기초 | 증가 | 당기말' as the table's own column names (test_r536_template_header_prior_caption.py)
    monkeypatch.setattr(rl, "_R536_TEMPLATE_HEADER_UNDER_PRIOR_CAPTION", False)
    assert _values(tmp_path, "전기 -", "<TH>당기초</TH><TH>증가</TH><TH>당기말</TH>") == BOTH


def test_caption_text_keeps_other_text():
    root = etree.fromstring("<R><P>내역은 다음과 같습니다 - (단위: 천원)</P><TABLE/></R>")
    assert rl._caption_text(root.find("TABLE")) == "내역은 다음과 같습니다 - (단위: 천원)"
