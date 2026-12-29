"""R471-c - fiscal-term blocks whose term sits in a row-spanning first column (에쓰씨엔지니어링 20140530001550).

The term row prints no amount ('제43기 | 유동 :') and the newest term's row ('제44(분)기 | 유동 :') is swallowed by the
header, so the line-based R471 never saw a term. The prior blocks were stored as current."""
from fin2.extract import note_scope as ns

HEADER = [("구      분", "계정과목"), ("제44(분)기", "  유동 :")]
BODY = [(0, "     매 출 채 권"), (7, "합   계"), (8, "제43기>  유동 :"), (9, "     매 출 채 권"),
        (17, "제42기>  유동 :"), (18, "     매 출 채 권")]


def test_newest_term_in_header_opens_prior_blocks():
    assert ns.bare_term_grid_marks(HEADER, BODY) == [(8, 1), (17, 1)]


def test_quarter_bracket_without_number_is_a_term():
    assert ns.term_block_marks([(1, "제44(분)기", "유동"), (2, "제43기", "유동")]) == {1: 0, 2: 1}


def test_ascending_table_is_left_alone():
    assert ns.bare_term_grid_marks([("제42기", "유동 :")], [(3, "제43기>유동 :")]) == []


def test_unshared_item_label_is_left_alone():
    assert ns.bare_term_grid_marks([("제44기", "유동 :")], [(3, "제43기>정기주주총회")]) == []


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R471C_BARE_QUARTER_BRACKET", False)
    assert ns.bare_term_grid_marks(HEADER, BODY) == []


def test_extraction_keeps_current_block_only(tmp_path):
    from fin2.extract.report_lines import extract_report_lines, prior_row_block_keys

    def block(term, a, b):
        return (f'<TR><TD ROWSPAN="3">{term}</TD><TD COLSPAN="2">  유동 :</TD></TR>'
                f"<TR><TD>매출채권</TD><TD>{a}</TD><TD>{b}</TD></TR>"
                f"<TR><TD>미수금</TD><TD>1,{a[-3:]}</TD><TD>2,{b[-3:]}</TD></TR>")

    xml = ('<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>'
           "<SECTION-2><TITLE>5. 재무제표 주석</TITLE><P>(단위 : 천원)</P><TABLE BORDER='1'><TBODY>"
           "<TR><TH>구분</TH><TH>계정과목</TH><TH>채권 총액</TH><TH>대손충당금</TH></TR>"
           + block("제44(분)기", "56,327", "2,132") + block("제43기", "67,700", "2,070") + block("제42기", "89,645", "1,955")
           + "</TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>")
    path = tmp_path / "20140530001550.xml"
    path.write_text(xml, encoding="utf-8")
    rows = extract_report_lines(str(path), rcept_no="20140530001550", corp_code="00121969", report_fiscal_year=2014,
                                report_fiscal_period="Q1", include_notes=True)
    prior = prior_row_block_keys(rows)
    kept = {x.value_raw or x.value_won for x in rows
            if x.statement == "note" and x.col_index == 0 and (x.basis, x.table_seq, x.row_order) not in prior}
    assert kept == {56327000, 1327000}
