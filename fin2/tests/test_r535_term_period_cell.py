"""R535 - a fiscal term with its printed period word beside a category ('매도가능금융자산' | '제 21(전)기') is a period cell (R495)."""
from lxml import etree

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.verification import machine_note as mn

NAME = "매도가능금융자산"
ROWS = [[NAME, "제 22(당)기", "유동", "-"], [NAME, "제 22(당)기", "비유동", "9,059,140"],
        [NAME, "제 21(전)기", "유동", "-"], [NAME, "제 21(전)기", "비유동", "9,022,110"]]

# 20170512002784 consolidated table 4, and a row of another category below it
XML = """<TABLE><TBODY>
<TR><TD COLSPAN="3">구분</TD><TD>수준1</TD><TD>합계</TD></TR>
<TR><TD ROWSPAN="4">매도가능금융자산</TD><TD ROWSPAN="2">제 22(당)기</TD><TD>유동</TD><TD>{first}</TD><TD></TD></TR>
<TR><TD>비유동</TD><TD>9,059,140</TD><TD>9,059,140</TD></TR>
<TR><TD ROWSPAN="2">제 21(전)기</TD><TD>유동</TD><TD>{second}</TD><TD></TD></TR>
<TR><TD>비유동</TD><TD>9,022,110</TD><TD>9,022,110</TD></TR>
<TR><TD COLSPAN="3">당기손익인식금융자산</TD><TD>7,000,000</TD><TD>7,000,000</TD></TR>
</TBODY></TABLE>"""


def test_rows_of_the_prior_term():
    assert ns.period_cell_prior_rows(ROWS) == {2: 1, 3: 1}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R535_TERM_PERIOD_CELL", False)
    assert ns.period_cell_prior_rows(ROWS) == {}


def test_prior_term_without_a_current_twin_is_left_alone():
    rows = [["결산배당", "제 21(전)기", "1,000"], ["중간배당", "제 22(당)기", "2,000"]]
    assert ns.period_cell_prior_rows(rows) == {}


def test_bare_term_and_header_row_are_not_read():
    assert ns.period_cell_prior_rows([["A", "제22기", "1,000"], ["A", "제21기", "2,000"]]) == {}
    assert ns.period_cell_prior_rows([["구분", "제22(당)기", "제21(전)기"], ["A", "1,000", "2,000"]]) == {}


def test_valueless_prior_term_of_a_pair_is_no_banner():
    rows = [["A", "제22(당)기", "1,000"], ["A", "제21(전)기", ""], ["B", "제22(당)기", "2,000"]]
    assert ns.blank_prior_pair_rows(rows) == {1}


def _load(monkeypatch, first, second):
    table = etree.fromstring(XML.format(first=first, second=second))
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_SEP_NOTE: [(table, "4. 공정가치")]})
    lines = rl.ReportLineList()
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2017,
                        report_fiscal_period="Q1", emit_mark=lines.note_row_marks.append)
    ns.scope_extracted_lines(lines)
    return [l.value_raw for l in lines if l.col_index == 0]


def test_loader_drops_the_prior_term_rows(monkeypatch):
    assert _load(monkeypatch, "-", "-") == ["9,059,140", "7,000,000"]
    assert _load(monkeypatch, "5,000,000", "6,000,000") == ["5,000,000", "9,059,140", "7,000,000"]
    monkeypatch.setattr(ns, "_R535_TERM_PERIOD_CELL", False)
    assert _load(monkeypatch, "-", "-") == ["9,059,140", "9,022,110", "7,000,000"]


def test_machine_drops_the_same_rows(tmp_path):
    path = tmp_path / "x.xml"
    path.write_text("<DOCUMENT><BODY><SECTION-2><TITLE>5. 재무제표 주석</TITLE>" + XML.format(first="5,000,000", second="6,000,000")
                    + "</SECTION-2></BODY></DOCUMENT>", encoding="utf-8")
    tables, _ = mn.load_source_tables(str(path))
    assert sorted({a[0] for a in tables[0].amounts}) == [5000000, 7000000, 9059140]
