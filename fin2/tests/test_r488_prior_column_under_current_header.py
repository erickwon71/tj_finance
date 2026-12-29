"""R488 - the prior half of a '당기말 | 전기말' pair under a header that is itself a current word is a prior column (조일알미늄
20220317000830 separate table 75). R488-b - a full-width '전기말:' row below an empty '당기말:' block, both swallowed by the header,
opens the prior block (서원 20241114000798 separate table 13)."""
from __future__ import annotations

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines
from fin2.verification import machine_note as mn

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>5. 재무제표 주석</TITLE>
<P>(2) 내역 (단위: 천원)</P><TABLE>"""
TAIL = "</TABLE>\n</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _read(labels):
    return ns.prior_columns_under_current_header(dict(enumerate(labels)))


@pytest.mark.parametrize("labels,prior", [
    # 조일알미늄: transactions '당기중' name no period, the balance group is '당기말'
    (["당기중>매출등>당기", "당기중>매출등>전기", "당기말>채권>당기말", "당기말>채권>전기말", "당기말>채무>당기말", "당기말>채무>전기말"], {3, 5}),
    # 주성엔지니어링: a glued '전기말장부금액' column beside the group is no prior group
    (["당기말>장부금액>자산", "당기말>평가손익 누계액>당기말>자산", "당기말>평가손익 누계액>전기말>자산", "전기말장부금액>자산"], {2}),
    # the repeated word is stored as one level: '당기 > 당기' reads '당기'
    (["당기", "당기>전기"], {1}),
    (["당기>매출원가:", "당기>전기>매출원가:"], {1}),
    (["당기>100bp 상승", "당기>100bp 하락", "당기>전기>100bp 상승", "당기>전기>100bp 하락"], {2, 3}),
    (["당기손익에 미치는 영향>제73(당)기", "당기손익에 미치는 영향>제72(전)기"], {1}),
])
def test_pairs(labels, prior):
    assert _read(labels) == prior


@pytest.mark.parametrize("labels", [
    ["당기>전기말", "당기>대손상각비", "당기>제각", "당기>당기말"],                          # DS단석: opening balance of a movement table
    ["당분기>전기초", "당분기>취득", "당분기>처분", "당분기>전기"],                           # 동성화인텍
    ["당분기>3/4 분기", "당분기>전분기", "전분기>3/4 분기", "전분기"],                        # 한국콜마: the inner word is the cumulative column
    ["당기말", "당기말>전기말", "전기말>당기말", "전기말"],                                 # 나무가: both groups print the pair
    ["지분율", "당분기말", "당분기말>전기말", "전기말>취득원가", "전기말>장부가액"],                # 휴비츠: swapped header cells
    ["당기말>취득원가", "당기말>상각누계액", "당기말>장부금액", "당기말>전기말"],                   # SK이노베이션: no current half
    ["당기>전기말 계약부채 잔액 중 당기에 인식한 수익"],
    [],
])
def test_not_read(labels):
    assert _read(labels) == set()


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R488_PAIR_UNDER_CURRENT_HEADER", False)
    assert _read(["당기", "당기>전기"]) == set()


def _doc(tmp_path, *trs):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + "".join(trs) + TAIL, encoding="utf-8")
    return p


def _values(path):
    lines = extract_report_lines(path, rcept_no="29990101000009", corp_code="99000001", report_fiscal_year=2024,
                                 report_fiscal_period="FY", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note"}


def _row(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def _full(text):
    return f'<TR><TD COLSPAN="3">{text}</TD></TR>'


PAIR = ('<TR><TD ROWSPAN="3">구 분</TD><TD COLSPAN="4">당기말</TD></TR>',
        '<TR><TD COLSPAN="2">채권</TD><TD COLSPAN="2">채무</TD></TR>', _row("당기말", "전기말", "당기말", "전기말"),
        _row("(주)가", "154,000", "153,111", "-", "122,094"), _row("합 계", "164,000", "163,111", "-", "132,094"))


def test_loader_and_machine_drop_the_prior_half(tmp_path):
    p = _doc(tmp_path, *PAIR)
    got = _values(p)                      # the current half of 채무 prints dashes only: the prior half is still recognised
    assert {154000000, 164000000} <= got and not got & {153111000, 163111000, 122094000, 132094000}
    grid = [["구 분"] + ["당기말"] * 4, ["구 분", "채권", "채권", "채무", "채무"], ["구 분", "당기말", "전기말", "당기말", "전기말"],
            ["(주)가", "154,000", "153,111", "-", "122,094"]]
    assert mn._prior_columns(grid) == {2, 4}


EMPTY_CURRENT = (_row("종속기업 명", "유동자산", "비유동자산"), _full("당분기말:"), _row("(주)대창", "", ""), _full("전기말:"),
                 _row("(주)대창", "455,210", "304,321"))


def test_empty_current_block_then_prior_block(tmp_path, monkeypatch):
    p = _doc(tmp_path, *EMPTY_CURRENT)
    assert not _values(p) & {455210000, 304321000}
    monkeypatch.setattr(ns, "_R488B_EMPTY_CURRENT_BLOCK", False)
    assert {455210000, 304321000} <= _values(p)


def test_a_later_current_banner_ends_the_block(tmp_path):
    p = _doc(tmp_path, *EMPTY_CURRENT, _full("당분기말:"), _row("(주)대창", "555,210", "404,321"))
    got = _values(p)
    assert {555210000, 404321000} <= got and 455210000 not in got


def test_a_current_title_above_the_column_header_proves_nothing(tmp_path):
    p = _doc(tmp_path, _full("당분기"), _row("구 분", "토지", "건물"), _full("전기말"), _row("취득원가", "374,022", "971,660"))
    assert {374022000, 971660000} <= _values(p)
