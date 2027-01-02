"""R466 (2026-12-28): the 당기 of a profit-or-loss item or category name ('당기손익-공정가치…', '당기순이익') does not block a prior caption.

20211115002152 consolidated table 11: '나. 제 61(전) 기' above '상각후원가… | 당기손익-공정가치측정 금융자산 | …' was stored as current.
Run: pytest fin2/tests/test_r466_item_name_is_no_period.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    monkeypatch.setattr(rl, "_R466_ITEM_NAME_IS_NO_PERIOD", True)
    # R536 reads the same twin tables by another way (its own tests: test_r536_template_header_prior_caption.py)
    monkeypatch.setattr(rl, "_R536_TEMPLATE_HEADER_UNDER_PRIOR_CAPTION", False)


@pytest.mark.parametrize("labels", [
    ["상각후원가로 측정하는 금융자산", "당기손익-공정가치측정 금융자산"], ["당기손익인식금융자산", "합계"], ["손익인식부분>당기손익", "손익인식부분>기타포괄손익"],
    ["자산", "부채", "매출액", "당기순이익(손실)"], ["매출액", "당분기순손익", "당분기총포괄손익"], ["당 기 순 손 익"], ["(단위:천원)>당기총포괄이익"],
    ["당기법인세", "이연법인세"], ["당기근무원가", "이자원가"], ["기초", "당기손익 반영", "기말"], ["전기초", "당기손익인식", "전기말"], ["당3분기순이익"],
])
def test_item_names_do_not_block(labels):
    assert not rl._header_blocks_prior_caption(labels)


@pytest.mark.parametrize("labels", [
    ["당기", "전기"], ["기초", "당기 증가", "당기말"], ["당기>손익"], ["당분기말>자산", "당기순이익"], ["제 52(당) 기", "당기손익"], ["당기 이익잉여금"],
    ["당기 손실충당금 전입"], ["당기순이익", "전기순이익"], ["당분기순손익", "지배기업 귀속 전분기순손익"], ["당기누계"], ["당기상각액"],
])
def test_period_words_still_block(labels):
    assert rl._header_blocks_prior_caption(labels)


def _table(a, b, second):
    return (f"<TABLE><TR><TH>회사명</TH><TH>자산총계</TH><TH>{second}</TH></TR>"
            f"<TR><TD>가나</TD><TD>{a}</TD><TD>{b}</TD></TR><TR><TD>다라</TD><TD>{a}</TD><TD>{b}</TD></TR></TABLE>")


def _values(tmp_path, second, prior="나. 전기"):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"<P>가. 당기</P>{_table('5,555', '6,666', second)}<P>{prior}</P>{_table('1,111', '2,222', second)}"
                 "</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000009", corp_code="99000009",
                                    report_fiscal_year=2025, report_fiscal_period="FY", include_notes=True)
    # these tables declare no unit, the figures are read from either field
    return sorted({l.value_won or l.value_raw for l in lines if l.statement == "note" and (l.value_won or l.value_raw)}, key=str)


@pytest.mark.parametrize("second", ["당기손익-공정가치측정 금융자산", "당기순이익"])
@pytest.mark.parametrize("prior", ["나. 전기", "나. 제16(전)기말"])                 # R440 and R465 captions
def test_prior_table_is_dropped_and_the_switch_restores_it(tmp_path, monkeypatch, second, prior):
    on = _values(tmp_path, second, prior)
    assert len(on) == 2
    monkeypatch.setattr(rl, "_R466_ITEM_NAME_IS_NO_PERIOD", False)
    off = _values(tmp_path, second, prior)
    assert len(off) == 4 and set(on) < set(off)


def test_period_header_keeps_the_table(tmp_path):
    assert len(_values(tmp_path, "당기말")) == 4
