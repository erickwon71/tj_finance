"""R417 - a period banner row INSIDE a note table body ('전기말:' with no amount) re-labels the rows below it.
20160513005473 separate table 8 printed `당1분기말:` (all '-') and `전기말:` (44,999) blocks; the prior block was
loaded under the header's `당1분기말:` label. Now the prior block is read as prior and R411 does not load it."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>금융상품 수준별 공정가치 (단위: 천원)</P>
<TABLE>
<TR><TD>구분</TD><TD>수준 1</TD><TD>수준 2</TD><TD>합계</TD></TR>
<TR><TD COLSPAN="4">당1분기말:</TD></TR>
<TR><TD COLSPAN="4">금융부채</TD></TR>
<TR><TD>파생상품부채</TD><TD>-</TD><TD>-</TD><TD>-</TD></TR>
<TR><TD COLSPAN="4">전기말:</TD></TR>
<TR><TD COLSPAN="4">금융부채</TD></TR>
<TR><TD>파생상품부채</TD><TD>-</TD><TD>44,999</TD><TD>44,999</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="Q1", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_banner_detection_is_narrow():
    assert ns.body_period_banner("전기말:", ["", ""]) == 1
    assert ns.body_period_banner("당기말", []) == 0
    assert ns.body_period_banner("전기말:", ["1,000"]) is None          # prints an amount: a data row
    assert ns.body_period_banner("전기오류수정이익 및 기타", []) is None
    assert ns.body_period_banner("금융부채", []) is None


def test_banner_label_leads_only_when_the_period_differs():
    assert ns.banner_col_label("전기말:", "수준 2>당1분기말:>금융부채") == "전기말:>수준 2>당1분기말:>금융부채"
    assert ns.banner_col_label("당기말:", "당기말>금융부채") == "당기말>금융부채"
    assert ns.banner_col_label(None, "x") == "x"


def test_prior_block_is_not_loaded_under_the_current_label(tmp_path):
    rows = _rows(tmp_path)
    assert not [l for l in rows if l.value_won == 44999000]


def test_switch_off_keeps_the_old_reading(tmp_path):
    ns._R417_BODY_PERIOD_BANNER = False
    ns._R411C_PRIOR_ROW_BLOCKS = False   # R411-c drops the rows under a '전기말:' row marker whatever the header says
    try:
        rows = _rows(tmp_path)
    finally:
        ns._R417_BODY_PERIOD_BANNER = True
        ns._R411C_PRIOR_ROW_BLOCKS = True
    assert [l for l in rows if l.value_won == 44999000]


def test_fvtpl_category_is_not_the_current_period():
    # R417-b: '당기손익인식금융부채>전 기 말>장부금액' (20160513005473 separate table 9) is a prior-period column
    assert ns.is_prior_period_label("당기손익인식 금융부채>전 기 말>장부금액>금융자산 :>대여금 및 수취채권")
    assert ns.period_rank("당기손익인식금융자산") is None
    assert ns.period_rank("당기>매출") == 0
    assert ns.period_rank("당기손익>전기손익") == 0      # '전기손익' is no bare prior word
    assert ns.period_rank("당기손익>전기") == 1          # R411-i: category lead + exact prior word is the prior column


def test_r417d_prior_column_is_not_made_current_by_a_current_banner():
    # R417-d: '당기말' banner row above a column that names the prior period ('전기말>토지') keeps the column prior
    assert ns.banner_col_label("당기변동액", "전기말>토지") == "전기말>토지"
    assert ns.is_prior_period_label(ns.banner_col_label("당기말", "전기>소프트웨어"))
    # a swallowed body banner with a colon ('전기초:') is no column header: the later '당기말:' banner still leads
    assert ns.banner_col_label("당기말:", "전기초:") == "당기말:>전기초:"
    # no period word in the column: the banner still leads, a prior banner above a current header still wins
    assert ns.banner_col_label("당기말", "소프트웨어") == "당기말>소프트웨어"
    assert ns.banner_col_label("전기말:", "당1분기말:>금융부채") == "전기말:>당1분기말:>금융부채"


def test_r417d_switch_off():
    ns._R417D_PRIOR_COLUMN_KEEPS = False
    try:
        assert ns.banner_col_label("당기변동액", "전기말>토지") == "당기변동액>전기말>토지"
    finally:
        ns._R417D_PRIOR_COLUMN_KEEPS = True


def test_r469_paired_prior_column_below_a_current_banner():
    # R469 (SK바이오팜 20210316000773): '회사명>당기말 | 전기말' under a body '당기:' banner keeps the prior column prior
    cur, prior = "Kinisi Ltd.>당기말>당기말:", "Kinisi Ltd.>전기말>당기말:"
    assert ns.banner_col_label("당기:", prior, [cur, prior]) == prior
    assert ns.banner_col_label("당기:", cur, [cur, prior]) == cur
    assert ns.is_prior_period_label(prior)
    # no current twin under the same parent: the banner leads as before
    assert ns.banner_col_label("당기:", prior, [prior]) == f"당기:>{prior}"
    assert ns.banner_col_label("당반기", "산업재산권>전기말", ["산업재산권>전기말", "합 계>전기말"]) == "당반기>산업재산권>전기말"
    assert not ns.paired_prior_column(prior, ["Other Co>당기말>당기말:", prior])


def test_r469_switch_off():
    ns._R469_PAIRED_PRIOR_COLUMN_KEEPS = False
    try:
        assert ns.banner_col_label("당기:", "A>전기말", ["A>당기말", "A>전기말"]) == "당기:>A>전기말"
    finally:
        ns._R469_PAIRED_PRIOR_COLUMN_KEEPS = True


def test_r472_paired_prior_term_column_below_a_current_banner():
    # R472 (신원 20230515000851): '제 51(당) 기 1분기 | 제 50(전) 기' under an amount-free '당기변동액' row keeps the prior column prior
    cur, prior = "(단위: 천원)>제 51(당) 기 1분기", "(단위: 천원)>제 50(전) 기"
    assert ns.banner_col_label("당기변동액", prior, [cur, prior]) == prior
    assert ns.banner_col_label("당기변동액", cur, [cur, prior]) == f"당기변동액>{cur}"
    assert ns.is_prior_period_label(prior)
    # no current-term twin: the banner leads as before
    assert ns.banner_col_label("당기변동액", prior, [prior]) == f"당기변동액>{prior}"


def test_r472_switch_off():
    cur, prior = "제 21(당)기", "제 20(전)기"
    ns._R472_PAIRED_PRIOR_TERM_COLUMN_KEEPS = False
    try:
        assert ns.banner_col_label("당기변동액", prior, [cur, prior]) == f"당기변동액>{prior}"
    finally:
        ns._R472_PAIRED_PRIOR_TERM_COLUMN_KEEPS = True


def test_r423_figure_text_is_no_period_banner():
    from fin2.extract.note_scope import body_period_banner
    assert body_period_banner("전기 3,300원(66%)", ()) is None       # a dividend label-stack line, not a banner
    assert body_period_banner("전기말:", ()) == 1
    assert body_period_banner("당기말", ()) == 0
