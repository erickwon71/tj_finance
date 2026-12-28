"""R463 - a unit declaration whose word is printed with a gap ('(단 위:천원)') is read like '(단위:천원)'."""
from __future__ import annotations

import pytest
from lxml import etree

from fin2.extract.report_lines import _note_heading, _prior_caption_word, _prior_lead_line, note_column_units
from parser.common import amount_normalizer as an
from parser.common.amount_normalizer import (detect_unit_declaration, detect_unit_tokens,
                                             has_blank_unit_declaration)


@pytest.mark.parametrize("text, tokens, mult", [
    ("연결회사의 유동성 위험 분석내역은 다음과 같습니다 (단 위:천원).", ["천원"], 1_000),   # 20160329001239 table 9
    ("(단 위 :천원)", ["천원"], 1_000),                                                    # 20210317000675
    ("(단 위 : 천원 )", ["천원"], 1_000),
    ("니 다(단 위 : 백 만원).", ["백만원"], 1_000_000),                                     # 20210315000941
    ("(단 위:원)", ["원"], 1),
    ("(단　 위 ： 천원)", ["천원"], 1_000),                                                 # full-width gap and colon
    ("(원화단\n위:\n원, 외화단위:USD,JPY,EUR)", ["원", "USD", "JPY", "EUR"], 1),            # 20160816001153
    ("(단 위 : %)", ["%"], None),
])
def test_spaced_unit_word_is_a_declaration(text, tokens, mult):
    assert detect_unit_tokens(text) == tokens
    assert detect_unit_declaration(text) == mult


@pytest.mark.parametrize("text", [
    "단 위",                                                 # a column header
    "구 분 단 위 금 액",
    "정부혁신관리평가단 위원 2005. 2~",                       # 20140814000988
    "3인 이상의 이사로 구성(단 위원 총수의 2/3 이상을 사외이사로 구성)",      # 20200813000597
    "금융복합기업집단 위험관리협의회",                         # 20240430000873
    "(단 위 천원)",                                          # no colon: not read
    "② 단       위: 1Kg 단위로 계산함. ③ 산출방법: 분기 평균",   # 20141114000483: prose after the colon
])
def test_other_prints_are_no_declaration(text):
    assert detect_unit_tokens(text) == []


def test_split_million_won_is_no_ten_thousand():
    """R463-b: 20181023000281 consolidated table 113 was stored x10,000 ('백' + '만원')."""
    assert detect_unit_declaration("부동산의 구성내역은 다음과 같습니다(단위 : 백 만원).") == 1_000_000
    assert detect_unit_tokens("(단위 : 백 만원, 천USD)") == ["백만원", "천USD"]
    assert detect_unit_tokens("(단위 : 만원)") == ["만원"]


def test_blank_spaced_declaration():
    assert has_blank_unit_declaration("(단 위 : )") is True


_DATA = ("<TABLE><TR><TD>구분</TD><TD>1년 미만</TD></TR><TR><TD>차입금</TD><TD>32,803,646</TD></TR>"
         "<TR><TD>전환사채</TD><TD>200,000</TD></TR></TABLE>")


def test_note_table_takes_its_own_spaced_unit(monkeypatch):
    root = etree.fromstring(f"<BODY><P>분석내역은 다음과 같습니다 (단 위:천원).</P>{_DATA}</BODY>")
    cu = note_column_units(root[1], {0: "1년 미만"})
    assert (cu.multiplier(0), cu.source(0)) == (1_000, "declared")
    monkeypatch.setattr(an, "_R463_SPACED_UNIT_WORD", False)
    assert note_column_units(root[1], {0: "1년 미만"}).source(0) == "undeclared"


@pytest.mark.parametrize("caption, word", [
    ("나. 전기 (단 위 : 원)", "전기"),                # 20170331004459 separate table 57
    ("<전기말> (단 위 : 천원)", "전기말"),            # 20240814002325 separate table 2
    ("(전분기) (단 위 : 천원)", "전분기"),            # 20141128001095 consolidated table 58
    ("가. 당기 (단 위 : 원)", None),
    ("전기 평가단 위원 (단 위 : 원)", None),
])
def test_prior_caption_with_a_spaced_unit(caption, word):
    root = etree.fromstring(f"<BODY><P>{caption.replace('<', '&lt;')}</P>{_DATA}</BODY>")
    assert _prior_caption_word(root[1]) == word


def test_prior_lead_line_with_a_spaced_unit():
    root = etree.fromstring(f"<BODY><P>- 전기 (단 위: 천원)</P>{_DATA}</BODY>")
    assert _prior_lead_line(root[1]) == "전기"


def test_spaced_unit_line_is_no_table_title():
    root = etree.fromstring(f"<BODY><P>가. 유동성 위험</P><P>(단 위:천원)</P>{_DATA}</BODY>")
    assert _note_heading(root[2]) == "가. 유동성 위험"
