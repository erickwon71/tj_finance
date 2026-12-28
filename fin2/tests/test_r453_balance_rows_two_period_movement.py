"""R453 / mn70 - a roll-forward table of two periods (전기초 / 전기말 / [당기초] / 당기말 rows with amounts): only the current part is loaded."""
from __future__ import annotations

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines
from fin2.verification import machine_note as mn

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"

# (label, amount): the amount of a prior row starts with 1, of a current row with 2
NO_CURRENT_OPENING = [("전  기  초", "1,100"), ("기중 취득", "1,200"), ("전  기  말", "1,300"),       # 20160330001659 table 53
                      ("기중 취득", "2,100"), ("기중 처분", "(2,200)"), ("당  기  말", "2,300")]
WITH_CURRENT_OPENING = [("전기초", "1,100"), ("무상감자", "(1,200)"), ("전기말", "1,300"),              # 20150331000673 table 110
                        ("당기초", "2,100"), ("유상증자", "2,200"), ("당기말", "2,300")]
BLANK_CURRENT_OPENING = [("전기초", "1,100"), ("유상증자(*)", "1,200"), ("전기말", "1,300"),            # 20260814002251 table 109
                         ("당기초", ""), ("전환사채의 발행", "2,200"), ("당반기말", "2,300")]
SUFFIXED = [("전기초 순부채", "1,100"), ("현금흐름", "1,200"), ("전기말 순부채", "1,300"),
            ("현금흐름", "2,200"), ("당분기말 순부채", "2,300")]
DATED = [("전기초(2014.01.01)", "1,100"), ("증가", "1,200"), ("전기말(2014.12.31)", "1,300"),
         ("당기초(2015.01.01)", "2,100"), ("증가", "2,200"), ("당기말(2015.12.31)", "2,300")]
TWO_CYCLES = NO_CURRENT_OPENING + [("전기초", "1,400"), ("감가상각비", "1,500"), ("전기말", "1,600"),
                                   ("감가상각비", "2,500"), ("당기말", "2,600")]
CURRENT_FIRST = [("당기초", "2,100"), ("증가", "2,200"), ("당기말", "2,300"),
                 ("전기초", "1,100"), ("증가", "1,200"), ("전기말", "1,300")]
ZERO_OPENING = [("전기초", "-"), ("취득", "1,200"), ("전기말", "1,300"), ("취득", "2,200"), ("당기말", "2,300")]
RESTATED = [("전기초(보고금액)", "1,100"), ("회계정책 변경효과", "1,150"), ("전기초(재작성)", "1,170"), ("증가", "1,200"),
            ("전기말", "1,300"), ("당기초", "2,100"), ("당기말", "2,300")]
BLANK_PRIOR_END = [("전기초", "1,100"), ("기중 취득", ""), ("전분기말", ""),                                # 20141128001509 table 11
                   ("당기초", "2,100"), ("기중 취득", "2,200"), ("당분기말", "2,300")]
BLANK_PRIOR_END_NO_OPENING = [("전기초", "1,100"), ("상계", "1,200"), ("전기말", ""),                         # 20170512004343 table 21
                              ("상계", "2,200"), ("당기말", "2,300")]
BLANK_PRIOR_OPENING = [("전기초", ""), ("취득", "1,200"), ("전기말", "1,300"), ("취득", "2,200"), ("당기말", "2,300")]
BANNERS_AND_BALANCES = [("전기", ""), ("전기초순장부금액", "1,100"), ("취득", "1,200"), ("전기말순장부금액", "1,300"),    # 20241113000110 table 32
                        ("당분기", ""), ("당기초순장부금액", "2,100"), ("취득", "2,200"), ("당분기말순장부금액", "2,300")]
PRIOR_ONLY = [("전기초", "1,100"), ("증가", "1,200"), ("전기말", "1,300")]
# R453-b: the row under the prior end balance names what was held at the prior end (20200330003936 consolidated table 238)
HELD_AT_PRIOR_END = [("전기초 장부금액(수준 3)", "1,100"), ("매입", "1,200"), ("전기말 장부금액(수준 3)", "1,300"),
                     ("전기말 현재 보유중인 자산ㆍ부채의 미실현손익의 변동액으로서 당기손익으로 인식한 금액", "1,400")]
HELD_THEN_CURRENT = HELD_AT_PRIOR_END + [("매입", "2,200"), ("당기말 장부금액(수준 3)", "2,300"),
                                         ("당기말 현재 보유중인 자산ㆍ부채와 관련하여 당기손익으로 인식한 금액", "2,400")]
ALL = [HELD_AT_PRIOR_END, HELD_THEN_CURRENT, NO_CURRENT_OPENING, WITH_CURRENT_OPENING, BLANK_CURRENT_OPENING, SUFFIXED, DATED, TWO_CYCLES, CURRENT_FIRST,
       ZERO_OPENING, RESTATED, BLANK_PRIOR_END, BLANK_PRIOR_END_NO_OPENING, BLANK_PRIOR_OPENING, BANNERS_AND_BALANCES,
       PRIOR_ONLY]


def test_a_current_banner_survives_a_header_that_swallowed_the_prior_banner(tmp_path):
    # two amount columns: '전기' right under the header is read as a header row, so the columns say '토지>전기'
    def tr(*c):
        return "<TR>" + "".join(f"<TD>{x}</TD>" for x in c) + "</TR>"
    body = ("<P>(2) 변동 내역</P><P>(단위: 천원)</P><TABLE>" + tr("구분", "토지", "건물") + tr("전기")
            + "".join(tr(a, b, b) for a, b in BANNERS_AND_BALANCES[1:4]) + tr("당분기")
            + "".join(tr(a, b, b) for a, b in BANNERS_AND_BALANCES[5:]) + "</TABLE>\n")
    p = tmp_path / "s.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000009", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="Q3", include_notes=True)
    assert {l.value_won for l in lines if l.statement == "note" and l.value_won} == {2100000, 2200000, 2300000}


def _num(s):
    return int(s.strip("()").replace(",", "")) * 1000


def _loaded(tmp_path, rows):
    def tr(*c):
        return "<TR>" + "".join(f"<TD>{x}</TD>" for x in c) + "</TR>"
    # a second amount column with a full number keeps the table a data table
    body = "<P>(2) 변동 내역</P><P>(단위: 천원)</P><TABLE>" + tr("구분", "토지") + "".join(tr(*r) for r in rows) + "</TABLE>\n"
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000008", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {abs(l.value_won) for l in lines if l.statement == "note" and l.value_won}


@pytest.mark.parametrize("rows", ALL)
def test_only_the_current_part_is_loaded(tmp_path, rows):
    assert _loaded(tmp_path, rows) == {_num(a) for _, a in rows if a.strip("(").startswith("2")}


@pytest.mark.parametrize("rows", ALL)
def test_the_machine_drops_the_same_rows(rows):
    grid = [["구분", "토지"]] + [list(r) for r in rows]
    prior = mn._prior_block_rows(grid)
    kept = {a for i, (_, a) in enumerate(rows, 1) if i not in prior and _is_amount(a)}
    assert kept == {a for _, a in rows if a.strip("(").startswith("2")}


def _is_amount(a):
    return any(ch.isdigit() for ch in a)


def test_switch_off_is_the_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R453_BALANCE_ROWS", False)
    assert _loaded(tmp_path, NO_CURRENT_OPENING) == {1100000, 1200000, 2300000}


def test_r453b_switch_off_leaves_the_held_row(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R453B_HELD_AT_PRIOR_END", False)
    assert _loaded(tmp_path, HELD_AT_PRIOR_END) == {1400000}


def test_r453b_other_rows_below_the_prior_end_stay(tmp_path):
    # 20180515000888 consolidated table 50: the last row is the current balance with a misprinted date
    rows = [("2017.01.01(전기초)", "1,100"), ("2017.12.31(전기말)", "1,300"), ("2018.0.31(당분기말)3", "2,300")]
    assert _loaded(tmp_path, rows) == {2300000}


@pytest.mark.parametrize("rows", [
    # R453-b: without a prior end balance above it the held row proves nothing (it may be a misprint in a current table)
    [("기초 장부금액", "2,100"), ("매입", "2,200"), ("전기말 현재 보유중인 자산과 관련하여 당기손익으로 인식한 금액", "2,300")],
    [("전기초", "2,100"), ("증가", "2,200"), ("당기말", "2,300")],         # no prior end, no current opening: not two periods
    [("전기초", "2,100"), ("증가", "2,200")],
    [("파주전기초자(주)", "2,100"), ("전기초미행사수량", "2,200"), ("당기초", "2,300")],
])
def test_other_tables_keep_every_row(tmp_path, rows):
    assert _loaded(tmp_path, rows) == {_num(a) for _, a in rows}


def test_a_block_with_its_own_item_rows_is_no_balance_row():
    assert ns.balance_row_kind("전기말>취득원가") is None
    assert ns.balance_row_kind("2014-01-01>전기초") == ns.PRIOR_OPEN
    assert ns.balance_row_kind("전기말(당기초)") == ns.CURRENT_OPEN
    assert ns.balance_row_kind("전기말") == ns.PRIOR_END
    assert ns.balance_row_kind("당기손익") is None
    assert mn._balance_seq([["전기초", "자본금", "합계"], ["전기말", "취득원가", "1,000"]]) == []


def test_r456_a_date_range_column_is_no_label_part(monkeypatch):
    # 20210817001642 table 156: 구분 | 기간 | 주식수
    assert ns.balance_row_kind("전기초>2020.01.01~2020.06.30") == ns.PRIOR_OPEN
    assert ns.balance_row_kind("당기초>2021.01.01 ∼ 2021.06.30") == ns.CURRENT_OPEN
    assert ns.balance_row_kind("전기말>취득원가") is None
    assert ns.balance_row_kind("전기초>2020.01.01~06.30") is None        # an end date without a year is not read
    monkeypatch.setattr(ns, "_R456_DATE_RANGE_SEGMENT", False)
    assert ns.balance_row_kind("전기초>2020.01.01~2020.06.30") is None


def test_r470_an_oddly_printed_date_column_is_no_label_part(monkeypatch):
    # 20200330003369 '201801.01.', 20210319001314 '19.01.01', 20180515001258 '201.12.31'
    assert ns.balance_row_kind("전기초>201801.01.") == ns.PRIOR_OPEN
    assert ns.balance_row_kind("당기초>20.01.01") == ns.CURRENT_OPEN
    assert ns.balance_row_kind("전기말(당기초)>201.12.31") == ns.CURRENT_OPEN
    assert ns.balance_row_kind("전기초>1,234.5") is None                  # an amount is no date
    assert ns.balance_row_kind("전기초>2020.01.01~06.30") is None         # a range keeps the R456 rule
    monkeypatch.setattr(ns, "_R470_ODD_DATE_SEGMENT", False)
    assert ns.balance_row_kind("전기초>201801.01.") is None


def test_r470_the_prior_block_is_cut_and_the_current_block_is_loaded(tmp_path):
    def tr(*c):
        return "<TR>" + "".join(f"<TD>{x}</TD>" for x in c) + "</TR>"
    body = ("<P>(3) 자본금의 변동내역</P><P>(단위: 주)</P><TABLE>" + tr("구분", "일자", "주식수")
            + tr("전기초", "19.01.01", "1,100") + tr("전기변동", "19.09.25", "1,200") + tr("전기말", "19.12.31", "1,300")
            + tr("당기초", "20.01.01", "2,100") + tr("당기변동", "20.09.25", "2,200") + tr("당기말", "20.12.31", "2,300")
            + "</TABLE>\n")
    p = tmp_path / "r.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000008", corp_code="99000001",
                                 report_fiscal_year=2020, report_fiscal_period="FY", include_notes=True)
    assert {l.value_raw for l in lines if l.statement == "note"} == {"2,100", "2,200", "2,300"}


def test_r456_only_the_current_block_of_a_share_count_table_is_loaded(tmp_path):
    def tr(*c):
        return "<TR>" + "".join(f"<TD>{x}</TD>" for x in c) + "</TR>"
    body = ("<P>(2) 가중평균유통보통주식수</P><P>(단위: 주)</P><TABLE>" + tr("구분", "기간", "주식수")
            + tr("전기초", "2020.01.01~2020.06.30", "1,100") + tr("주식선택권행사", "2020.02.03~2020.06.30", "1,200")
            + tr("합계", "", "1,300") + tr("당기초", "2021.01.01~2021.06.30", "2,100")
            + tr("주식선택권행사", "2021.03.02~2021.06.30", "2,200") + tr("합계", "", "2,300") + "</TABLE>\n")
    p = tmp_path / "r.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                 report_fiscal_year=2021, report_fiscal_period="H1", include_notes=True)
    got = {l.label_raw.split(">")[0] for l in lines if l.statement == "note"}
    assert got == {"당기초", "주식선택권행사", "합계"}
    assert {l.value_raw for l in lines if l.statement == "note"} == {"2,100", "2,200", "2,300"}


def test_the_machine_reads_the_first_line_of_a_stacked_row():
    grid = [["구분", "매출채권"], ["전기초&cr;대손상각비", "1,100&cr;1,200"], ["전기말", "1,300"],     # 20160330001248
            ["당기초&cr;대손상각비", "2,100&cr;2,200"], ["당기말", "2,300"]]
    assert mn._prior_block_rows(grid) == {1, 2}


def test_the_result_is_the_same_when_judged_again_after_the_rows_are_gone():
    # the store functions judge the already scoped lines once more
    bal = [(i, ns.balance_mark(t, ["1"])) for i, t in enumerate(["전기초", "취득", "전기말", "취득", "당기말"])]
    marks = [("separate", 1, i, m) for i, m in bal if m] + [("separate", 1, 2, 1), ("separate", 1, 4, 0)]

    class L:
        statement, basis, table_seq = "note", "separate", 1

        def __init__(self, r, t):
            self.row_order, self.label_raw = r, t
    lines = [L(i, t) for i, t in enumerate(["전기초", "취득", "전기말", "취득", "당기말"])]
    gone = ns.prior_row_block_keys(lines, marks)
    assert gone == {("separate", 1, r) for r in (0, 1, 2)}
    left = [l for l in lines if (l.basis, l.table_seq, l.row_order) not in gone]
    assert not ns.prior_row_block_keys(left, marks) & {(l.basis, l.table_seq, l.row_order) for l in left}
