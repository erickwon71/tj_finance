"""R526 (2027-01-01): '전기의 보고기간종료일 현재 …' names the PRIOR period's reporting date, and a sub-heading may be joined by a dash.

대성홀딩스 20211123000312 consolidated table 34 was stored as current. Run: pytest fin2/tests/test_r526_prior_reporting_date_caption.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


def _read(monkeypatch, text, labels=("취득원가", "장부가액>전기말"), fy=2018):
    monkeypatch.setattr(rl, "_lead_text", lambda table: text)
    return rl._prior_caption_sentence(None, [], labels, fy)


@pytest.mark.parametrize("text", [
    "가. 매도가능증권의 내역 -전기의 보고기간종료일 현재 매도가능증권의 내역은 다음과 같습니다(단위: 천원).",
    "나. 지분법 평가내역 -전기 중 종속기업 및 관계기업에 대한 지분법 평가내역은 다음과 같습니다.",
    "② 전기 보고기간종료일 현재 연결회사가 보유한 금융부채의 계약상 만기는 다음과 같습니다. (단위 : 천원)",
    "(2) 전기의 보고기간 종료일 현재 매도가능금융자산 및 만기보유금융자산의 내역은 다음과 같습니다(단위:천원).",
    "6-5 상품선물전분기 보고기간종료일 현재 미결제 상품선물의 내역은 다음과 같습니다.",
])
def test_prior_captions(monkeypatch, text):
    assert _read(monkeypatch, text) == "전기"
    monkeypatch.setattr(rl, "_R526_PRIOR_REPORTING_DATE", False)
    assert _read(monkeypatch, text) is None


@pytest.mark.parametrize("text", [
    "가. 당분기 및 전기의 보고기간종료일 현재 매입채무의 내역은 다음과 같습니다.",
    "(1) 당기와 전기의 보고기간 종료일 현재 현금의 내역은 다음과 같습니다.",
    "당기와전기 보고기간종료일 현재 현금의 내역은 다음과 같습니다.",
    "(*1) 분기 및 전기 보고기간종료일 현재 단기매매금융자산의 내역은 다음과 같습니다.",
    "(2) 전기 보고기간종료일 현재와 당기 보고기간종료일 현재 차입금의 내역은 다음과 같습니다.",
    "(2) 전기말 현재와 보고기간말 현재 차입금의 내역은 다음과 같습니다.",
    "보고기간종료일 현재 매도가능증권의 내역은 다음과 같습니다.",
    "당기 내역 및 전기 내역 - 당기와 전기 중 변동내역은 다음과 같습니다.",
    "(3) 재무제표의 재작성으로 인하여 전기 보고기간말 재무상태표에 미치는 영향은 다음과 같습니다.",
])
def test_other_text_is_no_prior_caption(monkeypatch, text):
    assert _read(monkeypatch, text) is None


def _values(tmp_path):
    def table(a, b):
        return ("<TABLE><TR><TH ROWSPAN='2'>회 사 명</TH><TH ROWSPAN='2'>취득원가</TH><TH>장부가액</TH></TR><TR><TH>전기말</TH></TR>"
                f"<TR><TD>지분증권</TD><TD>{a}</TD><TD>{b}</TD></TR><TR><TD>출자금</TD><TD>{a}</TD><TD>{b}</TD></TR></TABLE>")
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"<P>가. 매도가능증권의 내역 -전기의 보고기간종료일 현재 매도가능증권의 내역은 다음과 같습니다(단위: 천원).</P>{table('1,111', '2,222')}"
                 "</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000010", corp_code="99000010",
                                    report_fiscal_year=2025, report_fiscal_period="FY", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note"}


def test_the_whole_prior_table_is_dropped(tmp_path, monkeypatch):
    assert _values(tmp_path) == set()
    monkeypatch.setattr(rl, "_R526_PRIOR_REPORTING_DATE", False)
    assert _values(tmp_path) == {1_111_000}
