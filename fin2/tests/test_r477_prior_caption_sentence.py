"""R477 (2026-12-29): a sentence above a note table that introduces it as a prior-period table ('(3) 전기 중 … 증감내역은 다음과 같습니다.').

판타지오 20200515002440 separate table 33 was stored as current. Also '<전기말 및 전분기>', 'ⅱ) 전기말' and the header item '당기공사수익금액'.
Run: pytest fin2/tests/test_r477_prior_caption_sentence.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    monkeypatch.setattr(rl, "_R477_PRIOR_CAPTION_SENTENCE", True)


def _read(monkeypatch, text, labels=("건물", "토지"), fy=2020):
    monkeypatch.setattr(rl, "_lead_text", lambda table: text)
    return rl._prior_caption_sentence(None, [], labels, fy)


@pytest.mark.parametrize("text", [
    "(3) 전기 중 투자부동산의 증감내역은 다음과 같습니다.",
    "(2) 전기말 현재 매도가능증권으로 분류된 유가증권의 내역은 다음과 같습니다.",
    "전분기 중 기본주당이익 산출내역은 다음과 같습니다.",
    "(1) 당기 중 취득은 없습니다.(2) 전기 중 유형자산의 변동은 다음과 같습니다. (단위 : 천원)",
    "(2) 전기 중 유형자산의 변동은 다음과 같습니다(단위 : 천원).",
    "13.2 전기 중 무형자산에 대한 장부금액 변동내역은 다음과 같습니다.",
    "(2) 전기 중 발생한 무형자산의 변동내역은 다음과 같습니다.",
    "전기말 현재 당기손익-공정가치측정금융자산의 내역은 다음과 같습니다.",
    "(2) 전분기의 비용의 성격별 분류는 다음과 같습니다.",
    "<전분기 및 전기말> (단위: 원)", "(전기말, 전반기)", "<전분기, 3개월> (단위 : 주)", "ⅱ) 전기말", "15-2. 전기말", "② 전분기(검토받지 않은 재무제표)",
])
def test_prior_captions(monkeypatch, text):
    assert _read(monkeypatch, text) == "전기"


@pytest.mark.parametrize("text", [
    "(2) 당기와 전기 중 유형자산의 변동내역은 다음과 같습니다.", "(2) 전기 중 및 당기 중 변동내역은 다음과 같습니다.",
    "(2) 전기말 현재와 보고기간말 현재 차입금의 내역은 다음과 같습니다.",
    "(2) 전기 중 발생한 사업결합의 이전대가는 다음과 같습니다.", "전기 중 당사가 발행한 전환사채의 내역은 다음과 같습니다.",
    "전기말에 공시된 운용리스약정을 할인한 금액과 리스부채의 차이는 다음과 같습니다.", "(3) 직전 회계연도 매출액의 5% 이상인 계약의 내역은 다음과 같습니다.",
    "전기 중 종속기업을 취득하였습니다. 상세내역은 다음과 같습니다.", "(*1) 전기 중 지분 추가 취득을 통해 종속기업에 포함되었습니다.",
    "(2) 전기 중 2020년 3월 31일까지의 변동내역은 다음과 같습니다.", "전기말 현재 희석증권은 없습니다.", "당기말 및 전기말", "<당분기 및 전기말>",
])
def test_other_text_is_no_prior_caption(monkeypatch, text):
    assert _read(monkeypatch, text) is None


@pytest.mark.parametrize("text", [
    "(2) 유형자산 담보제공 내역전기말 현재 당사의 채무와 관련하여 담보로 제공되어 있는 유형자산의 내역은 다음과 같습니다.",
    "(4) 자본의 변동 내역전기 중 자본의 주요 변동 내역은 다음과 같습니다.",
    "당분기말 현재 담보로 제공되어 있는 유형자산은 없으며, 전기말 현재 담보로 제공되어 있는 유형자산의 내역은 다음과 같습니다.",
    "(2) 담보제공 내역당반기말 현재 제공한 자산은 없으며 전기말 현재 제공한 자산의 내역은 다음과 같습니다.",
])
def test_heading_glued_to_the_sentence(monkeypatch, text):
    assert _read(monkeypatch, text) == "전기"


@pytest.mark.parametrize("text", [
    "당기와전기 중 주요 경영진에 대한 보상 금액은 다음과 같습니다.",
    "(2) 담보제공 내역 당기말과전기말 현재 내역은 다음과 같습니다.",
    "(2) 담보제공 내역전기말 현재와 당기말 현재 내역은 다음과 같습니다.",
])
def test_glued_text_that_is_no_prior_caption(monkeypatch, text):
    assert _read(monkeypatch, text) is None


def test_header_year_of_the_filing_keeps_the_table(monkeypatch):
    text = "(2) 전기 중 변동내역은 다음과 같습니다."
    assert _read(monkeypatch, text, ("2019년", "2020년"), 2020) is None
    assert _read(monkeypatch, text, ("2018년", "2019년"), 2020) == "전기"


def test_construction_item_names_do_not_block(monkeypatch):
    assert not rl._header_blocks_prior_caption(["당기공사수익금액", "누적공사원가"])
    assert rl._header_blocks_prior_caption(["당기공사수익", "전기공사수익"])
    monkeypatch.setattr(rl, "_R477_PRIOR_CAPTION_SENTENCE", False)
    assert rl._header_blocks_prior_caption(["당기공사수익금액", "누적공사원가"])


def _table(a, b, last="다라"):
    return (f"<TABLE><TR><TH>구분</TH><TH>건물</TH><TH>토지</TH></TR><TR><TD>가나</TD><TD>{a}</TD><TD>{b}</TD></TR>"
            f"<TR><TD>{last}</TD><TD>{a}</TD><TD>{b}</TD></TR></TABLE>")


def _count(tmp_path, last="다라"):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"<P>(1) 당기 중 변동내역은 다음과 같습니다.</P>{_table('5,555', '6,666')}"
                 f"<P>(2) 전기 중 변동내역은 다음과 같습니다.</P>{_table('1,111', '2,222', last)}"
                 "</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000010", corp_code="99000010",
                                    report_fiscal_year=2025, report_fiscal_period="FY", include_notes=True)
    return len({l.value_won or l.value_raw for l in lines if l.statement == "note" and (l.value_won or l.value_raw)})


def test_prior_table_is_dropped_and_the_switch_restores_it(tmp_path, monkeypatch):
    assert _count(tmp_path) == 2
    monkeypatch.setattr(rl, "_R477_PRIOR_CAPTION_SENTENCE", False)
    assert _count(tmp_path) == 4


def test_current_row_marker_keeps_the_table(tmp_path):
    assert _count(tmp_path, "당기말") == 4
