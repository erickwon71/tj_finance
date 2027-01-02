"""R536 (2027-01-02): column names like '당기말' of a reused header do not block the prior caption above the table.

20150327000866 consolidated table 8041: '(전기)' above '구분 | 기초 | 증가 | … | 당기말' was stored as current.
Run: pytest fin2/tests/test_r536_template_header_prior_caption.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


@pytest.mark.parametrize("labels", [
    ["기초", "증가(*1)", "상각", "손상", "기타증감", "당기말"], ["당기초", "취득", "대체", "처분", "감가상각비", "기타", "전기말"],
    ["당기취득액", "기초평가액", "기말평가액"], ["당기말순자산(주1)", "지분율", "장부금액"], ["기초", "당기증가(감소)", "기말"],
    ["당기초", "취득", "당반기말"], ["기초", "당분기 상각액", "기말"],
])
def test_movement_names_do_not_block(labels):
    assert rl._header_is_template(labels, [], [], 2014, "(전기)")


@pytest.mark.parametrize("labels", [
    ["당기", "전기"], ["당기말", "전기말"], ["당기말 장부금액", "전기말 장부금액"], ["당기>취득", "당기>처분"], ["제 52(당) 기", "취득"], ["당기말", "공정가치"],
    ["당기 인식", "당기말 누계액", "전기 인식", "전기말 누계액"], ["전기말", "현금흐름", "당기말"], ["기초", "취득", "당기말(2014년)"],
])
def test_other_headers_still_block_without_a_twin(labels):
    assert not rl._header_is_template(labels, [], [], 2014, "(전기)")


@pytest.mark.parametrize("labels, twin", [
    (["당기>매출", "당기>매입"], ["당분기>매출", "당분기>매입"]), (["당기말", "공정가치"], ["당기말", "공정가치"]), (["전기말", "현금흐름", "당기말"],) * 2,
])
def test_the_same_header_under_a_current_caption_is_a_template(labels, twin):
    assert rl._header_is_template(labels, [], [(True, rl._template_header(twin))], 2014, "② 전기")
    assert not rl._header_is_template(labels, [], [(False, rl._template_header(twin))], 2014, "② 전기")


@pytest.mark.parametrize("labels", [["당기", "전기"], ["당기말", "전기말"], ["제 52(당) 기"]])
def test_a_comparison_is_never_a_template(labels):
    assert not rl._header_is_template(labels, [], [(True, rl._template_header(labels))], 2014, "② 전기")


def test_contracts_in_progress_at_the_prior_end_are_a_current_disclosure():
    """20181114000690 consolidated table 53."""
    cap = "(4) 전기말 현재 진행중이었던 건설형계약과 관련한 회계추정변경에 따른 공사손익 변동금액은 다음과 같습니다."
    assert not rl._header_is_template(["공사손실충당부채", "당기영향", "향후영향", "합계"], [], [], 2018, cap)


def _table(head, a, b, c):
    return ("<TABLE><TR><TH>구분</TH>" + "".join(f"<TH>{h}</TH>" for h in head) + "</TR>"
            f"<TR><TD>개발비</TD><TD>{a}</TD><TD>{b}</TD><TD>{c}</TD></TR><TR><TD>영업권</TD><TD>{a}</TD><TD>{b}</TD><TD>{c}</TD></TR></TABLE>")


def _values(tmp_path, head, cur="(당기)", prior="(전기)"):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"<P>{cur}</P>{_table(head, '5,555', '6,666', '7,777')}<P>{prior}</P>{_table(head, '1,111', '2,222', '3,333')}"
                 "</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000009", corp_code="99000009",
                                    report_fiscal_year=2025, report_fiscal_period="FY", include_notes=True)
    return {str(l.value_raw or l.value_won) for l in lines if l.statement == "note"}


@pytest.mark.parametrize("head", [("기초", "상각", "당기말"), ("전기말", "현금흐름", "당기말"), ("당기>매출", "매입", "기타")])
def test_prior_table_is_dropped_and_the_switch_restores_it(tmp_path, monkeypatch, head):
    on = _values(tmp_path, head)
    monkeypatch.setattr(rl, "_R536_TEMPLATE_HEADER_UNDER_PRIOR_CAPTION", False)
    off = _values(tmp_path, head)
    assert on < off and len(off - on) >= 2
    assert not any("1,111" in v or "1111" in v for v in on)


def test_the_current_table_stays(tmp_path):
    assert len(_values(tmp_path, ("기초", "상각", "당기말"), cur="(당기)", prior="(당기 계속)")) == 6
