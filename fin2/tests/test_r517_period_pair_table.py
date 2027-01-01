"""R517 - a table made of '당기말 X' / '전기말 X' rows only is a comparison: its '전기말 X' rows are prior."""
from lxml import etree

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.verification import machine_note as mn

HEAD = ["구분", "1년미만", "합     계"]
CUR = ["당기말 &cr;확정급여채무", "3,080,627,894", "52,846,359,998"]
PRI = ["전기말&cr;확정급여채무", "696,821,792", "48,092,691,752"]


def test_prior_row_below_its_current_twin():
    assert ns.period_pair_prior_rows([CUR, PRI]) == {1}
    assert ns.period_pair_prior_rows([HEAD, CUR, PRI]) == {2}                    # the verification side passes the header too
    assert ns.period_pair_prior_rows([["당반기말(*)", "1,000"], ["전기말(*)", "2,000"]]) == {1}


def test_two_items_each_with_its_pair():
    rows = [["당기말 확정급여채무", "1,000"], ["전기말 확정급여채무", "2,000"],
            ["당기말 급여지급액", "3,000"], ["전기말 급여지급액", "4,000"]]
    assert ns.period_pair_prior_rows(rows) == {1, 3}


def test_calculation_table_keeps_the_opening_balance():
    rows = [["당기말 이연법인세부채", "1,000"], ["전기말 이연법인세부채", "2,000"], ["이연법인세부채 증가(감소)", "(1,000)"]]
    assert ns.period_pair_prior_rows(rows) == set()
    rows[2] = ["이연법인세부채 증가(감소)", "-"]                                  # a dash row has no stored line but it is a row
    assert ns.period_pair_prior_rows(rows) == set()


def test_movement_table_led_by_the_prior_balance_is_left_alone():
    assert ns.period_pair_prior_rows([["전기말 장부금액", "1,000"], ["당기말 장부금액", "2,000"]]) == set()
    assert ns.period_pair_prior_rows([["취득", "-"], ["당기말 장부금액", "2,000"], ["전기말 장부금액", "1,000"]]) == set()


def test_prior_row_without_a_twin_is_left_alone():
    assert ns.period_pair_prior_rows([["당기말 확정급여채무", "1,000"], ["전기말 사외적립자산", "2,000"]]) == set()
    assert ns.period_pair_prior_rows([["당기말", "1,000"], ["전기말", "2,000"]]) == set()      # exact markers: R411-c


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R517_PERIOD_PAIR_TABLE", False)
    assert ns.period_pair_prior_rows([CUR, PRI]) == set()


def _rows_xml():
    return "".join("<TR>" + "".join(f"<TD>{c.replace('&cr;', ' ')}</TD>" for c in r) + "</TR>" for r in (HEAD, CUR, PRI))


def _load(monkeypatch):
    table = etree.fromstring(f"<TABLE><TBODY>{_rows_xml()}</TBODY></TABLE>")
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_SEP_NOTE: [(table, "18. 퇴직급여제도")]})
    lines = rl.ReportLineList()
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2018,
                        report_fiscal_period="FY", emit_mark=lines.note_row_marks.append)
    ns.scope_extracted_lines(lines)
    return [l.value_raw for l in lines]


def test_loader_keeps_the_current_row_only(monkeypatch):
    assert _load(monkeypatch) == CUR[1:]
    monkeypatch.setattr(ns, "_R517_PERIOD_PAIR_TABLE", False)
    assert _load(monkeypatch) == CUR[1:] + PRI[1:]


def test_machine_drops_the_same_row(tmp_path):
    path = tmp_path / "x.xml"
    path.write_text(f"<DOCUMENT><BODY><SECTION-2><TITLE>5. 재무제표 주석</TITLE><TABLE><TBODY>{_rows_xml()}</TBODY></TABLE>"
                    "</SECTION-2></BODY></DOCUMENT>", encoding="utf-8")
    tables, _ = mn.load_source_tables(str(path))
    amounts = {a[0] for a in tables[0].amounts}
    assert 3080627894 in amounts and 696821792 not in amounts
