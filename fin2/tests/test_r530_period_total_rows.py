"""R530 - '당기 합계' / '전기 합계': the prior total row, and the prior rows above it, are not current figures."""
from lxml import etree

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.verification import machine_note as mn

HEAD = ["구 분", "국내", "남미주"]
# 세아베스틸지주 20150331003402 separate table 14 (shortened)
BLOCK = [HEAD, ["특수강", "1,833,847,624", "41,735,235"], ["자동차부품(주1)", "15,135,710", "-"],
         ["당기 합계", "1,848,983,334", "41,735,235"],
         ["특수강", "1,808,025,887", "21,108,106"], ["자동차부품(주1)", "14,798,969", "-"],
         ["전기 합계", "1,822,824,856", "21,108,106"]]


def test_prior_total_right_below_the_current_total():
    rows = [["구분", "취득원가"], ["오진상사(주)", "11,526"], ["당기말 계", "3,000"], ["전기말 계", "2,000"]]
    assert ns.period_total_prior_rows(rows) == {3}
    rows[2][0] = "합계"                                                         # 20160816001229: '합계' / '전기합계'
    assert ns.period_total_prior_rows(rows) == {3}


def test_lower_block_up_to_the_prior_total():
    assert ns.period_total_prior_rows(BLOCK) == {4, 5, 6}


def test_dated_items_and_a_prior_term_row_belong_to_the_lower_block():
    rows = [["2015.1.1~3.31", "28,526"], ["당분기 계", "2,567,340"], ["2014.1.1~3.31", "28,526"], ["전분기 계", "2,567,340"]]
    assert ns.period_total_prior_rows(rows) == {2, 3}
    rows = [["매입채무", "1,000"], ["당기말 합계", "1,000"], ["<제21(전)기>", "2,096"], ["매입채무", "5,385"], ["전기말 합계", "7,481"]]
    assert ns.period_total_prior_rows(rows) == {2, 3, 4}


def test_item_only_the_prior_period_had():
    rows = BLOCK[:6] + [["알루미늄압출", "1,000", "-"]] + BLOCK[6:]
    assert ns.period_total_prior_rows(rows) == {4, 5, 6, 7}


def test_table_of_total_rows_only_in_any_order():
    rows = [["", "단기차입금"], ["차입금 이자율 (%)", "BSBY, 3M SOFR"], ["전기말 합계", "19,341,000"], ["당분기말 합계", "19,794,000"]]
    assert ns.period_total_prior_rows(rows) == {2}


def test_stacked_amounts_in_the_current_total():
    rows = [["종속기업", "422,975"], ["당반기합계", "422,975&cr;- "], ["전기합계", "910,200"]]
    assert ns.period_total_prior_rows(rows) == {2}


def test_left_alone():
    assert ns.period_total_prior_rows([["당기 합계", "3,000"], ["전기 합계", "2,000"], ["증감", "1,000"]]) == set()
    # other rows below the current total than the ones above it: no second printing of the same table
    assert ns.period_total_prior_rows([["매출", "9"], ["당기 합계", "3,000"], ["유동", "1,000"], ["비유동", "2,000"],
                                       ["전기 합계", "2,000"]]) == set()
    assert ns.period_total_prior_rows([["임원배상보험", "3,000,000"], ["전기 계", "3,000,000"]]) == set()     # a prior-only table
    assert ns.period_total_prior_rows([["구분", "당기 합계", "전기 합계"], ["매출", "1,000", "2,000"]]) == set()  # column titles


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R530_PERIOD_TOTAL_ROWS", False)
    assert ns.period_total_prior_rows(BLOCK) == set()


def _rows_xml():
    return "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in BLOCK)


def _load(monkeypatch):
    table = etree.fromstring(f"<TABLE><TBODY>{_rows_xml()}</TBODY></TABLE>")
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_SEP_NOTE: [(table, "5. 부문정보")]})
    lines = rl.ReportLineList()
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2014,
                        report_fiscal_period="FY", emit_mark=lines.note_row_marks.append)
    ns.scope_extracted_lines(lines)
    return [l.label_raw for l in lines if l.col_index == 0]


def test_loader_keeps_the_current_block_only(monkeypatch):
    assert _load(monkeypatch) == ["특수강", "자동차부품(주1)", "당기 합계"]
    monkeypatch.setattr(ns, "_R530_PERIOD_TOTAL_ROWS", False)
    assert _load(monkeypatch) == [r[0] for r in BLOCK[1:]]


def test_machine_drops_the_same_rows(tmp_path):
    path = tmp_path / "x.xml"
    path.write_text(f"<DOCUMENT><BODY><SECTION-2><TITLE>5. 재무제표 주석</TITLE><TABLE><TBODY>{_rows_xml()}</TBODY></TABLE>"
                    "</SECTION-2></BODY></DOCUMENT>", encoding="utf-8")
    tables, _ = mn.load_source_tables(str(path))
    amounts = {a[0] for a in tables[0].amounts}
    assert 1833847624 in amounts and 1808025887 not in amounts and 1822824856 not in amounts
