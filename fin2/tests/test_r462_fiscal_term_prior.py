"""R462 (2026-12-28): '제 51(전) 기' names the prior period - as a column header, as a banner row and in the machine (mn79).

일양약품 20230316000222 separate table 127 ('과목 | 제 52(당) 기 | 제 51(전) 기'), 20200330004611 consolidated table 50
('제5(전)기' over '당기손익 중 지분 해당액'), 20250513000398 separate table 101 (banner rows).
Run: pytest fin2/tests/test_r462_fiscal_term_prior.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import note_scope as ns  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402
from fin2.verification import machine_note as mn  # noqa: E402

UNIT = "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"


def _row(*cells, tag="TD"):
    return "<TR>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</TR>"


COLUMNS = (UNIT + "<TABLE>" + _row("과목", "제 52(당) 기", "제 51(전) 기", tag="TH")
           + _row("매출채권", "1,111", "2,222") + _row("합 계", "3,333", "4,444") + "</TABLE>")


def _banners(first, second):
    return (UNIT + "<TABLE>" + _row("구분", "식품", "합계", tag="TH")
            + f"<TR><TD COLSPAN='3'>{first}</TD></TR>" + _row("매출액", "1,111", "2,222") + _row("매출원가", "3,333", "4,444")
            + f"<TR><TD COLSPAN='3'>{second}</TD></TR>" + _row("매출액", "5,555", "6,666") + _row("매출원가", "7,777", "8,888")
            + "</TABLE>")


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000007",
                                 report_fiscal_year=2022, report_fiscal_period="FY", include_notes=True)
    return sorted(l.value_won // 1000 for l in lines if l.statement == "note" and l.value_won is not None)


@pytest.mark.parametrize("label", [
    "제 51(전) 기", "(단위: 천원)>제 49 (전) 기말", "제 21(전) 기 3/4분기>누적", "제10(전) 반기", "제 14기(전)기", "제 1 기 (전기)",
    "(전) 1분기", "제 17(전전) 기", "50(전)반기", "제 10(전) 기처분확정일 : 2021년 3월 24일", "<제 51(전) 기>>토지",
    "제5(전)기>당기손익 중 지분 해당액", "제5(전)기>기말", "제 31(전분)기", "제 38(전반) 기",
])
def test_prior_terms(label):
    assert ns.period_rank(label) == 1


@pytest.mark.parametrize("label, rank", [
    ("제 52(당) 기", None), ("제 14(당) 기 3분기:>제 13(전) 기:", None), ("합계>제 52(당) 기>제 51(전) 기", None),
    ("제9(당) 기 : 2019년 제8(전) 기 : 2018년", None), ("제 52(당) 기>전기말", 1), ("당기>제 51(전) 기", 0),
    ("제 51 기", None), ("3(전용)기계", None), ("(전)직원", None), ("2024년말(전기말)", None),
])
def test_other_labels_read_as_before(label, rank):
    assert ns.period_rank(label) == rank


def test_prior_column_is_not_loaded(tmp_path, monkeypatch):
    assert _values(tmp_path, COLUMNS) == [1111, 3333]
    monkeypatch.setattr(ns, "_R462_TERM_PERIOD", False)
    assert _values(tmp_path, COLUMNS) == [1111, 2222, 3333, 4444]


def test_prior_banner_block_is_not_loaded_in_either_order(tmp_path):
    assert _values(tmp_path, _banners("제 63(당) 기 1분기:", "제 62(전) 기 1분기:")) == [1111, 2222, 3333, 4444]
    assert _values(tmp_path, _banners("제 62(전) 기:", "제 63(당) 기:")) == [5555, 6666, 7777, 8888]


def test_prior_caption_does_not_override_a_header_with_both_terms(tmp_path):
    # 20181114002573 consolidated table 67: '(전기)' ended the paragraph above, the header names the current term itself
    assert _values(tmp_path, "<P>나. 전기</P>" + COLUMNS) == [1111, 3333]
    assert ns.names_current_term("(단위:백만원)>제 74(당) 기 3/4분기>금융수익")


OTHER = COLUMNS.replace("1,111", "1,234").replace("3,333", "3,456")          # a table that names the filing's current term, 52


@pytest.mark.parametrize("a, b, want", [
    ("제 52(전) 분기", "제 51(전) 분기", [1111, 1234, 3333, 3456]),             # the current column misprinted as '(전)' stays
    ("제 52(당) 분기", "제 52(전) 기", [1111, 1234, 3333, 3456]),               # only the number is misprinted: the word decides
    ("제 51(전) 기", "제 50(전) 기", [1234, 3456]),                             # a prior table of its own
])
def test_misprinted_current_term(tmp_path, a, b, want):
    table = COLUMNS.replace("제 52(당) 기", a).replace("제 51(전) 기", b)
    assert _values(tmp_path, OTHER + table) == want


def test_store_filter_keeps_what_the_extractor_kept(tmp_path):
    p = tmp_path / "n.xml"
    table = COLUMNS.replace("제 52(당) 기", "제 52(전) 분기").replace("제 51(전) 기", "제 51(전) 분기")
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{OTHER}{table}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000007",
                                 report_fiscal_year=2022, report_fiscal_period="FY", include_notes=True)
    notes = [l for l in lines if l.statement == "note"]
    assert len(notes) == 4 and not any(ns.note_line_excluded(l, lines) for l in notes)


def test_machine_guard_follows_the_loader():
    a = ["매출액", "1,111", "2,222"]
    head = ["과목", "제 52(전) 분기", "제 51(전) 분기"]
    assert mn._prior_columns([head, a], 52) == {2}
    assert mn._prior_columns([["과목", "제 52(당) 분기", "제 52(전) 기"], a], 52) == {2}


def test_machine_reads_the_same_blocks():
    head = ["구분", "식품", "합계"]
    cur, pri = ["제 63(당) 기 1분기:"] * 3, ["제 62(전) 기 1분기:"] * 3
    a, b = ["매출액", "1,111", "2,222"], ["매출액", "5,555", "6,666"]
    assert mn._prior_block_rows([head, cur, a, pri, b]) == {3, 4}
    assert mn._prior_block_rows([head, pri, b, cur, a]) == {1, 2}
    assert mn._prior_columns([head, pri, b, cur, a]) == set()
    assert mn._prior_columns([["과목", "제 52(당) 기", "제 51(전) 기"], a]) == {2}
