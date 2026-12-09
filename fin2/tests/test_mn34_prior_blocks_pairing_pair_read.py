"""mn34 (2026-12-07): machine-side fixes for the reopened note missing_row queue (no parser change).
(a) a prior-period row block ('전기말' ...) is not a source amount (R411), (b) the innermost label is compared
normalised on both sides, (c) a same-basis twin under a similar label is a pairing, (d) 'A (B)' cells read A on
both sides."""
from collections import Counter
from types import SimpleNamespace

from fin2.verification import machine_note as mn


def _src(amounts, basis="separate"):
    s = mn.SrcTable(idx=0, basis=basis)
    s.amounts = list(amounts)
    s.alt_amounts = list(amounts)
    s.values = tuple(a[0] for a in amounts)
    s.alt_values = s.values
    s.valueset = Counter(s.values)
    s.labels = frozenset(a[1] for a in amounts if a[1])
    return s


def _rows(table_seq, items, basis="separate"):
    return [SimpleNamespace(basis=basis, table_seq=table_seq, row_order=i, col_index=0, label_raw=lab,
                            col_label="", value_won=v, adecimal=0, value_raw=None)
            for i, (lab, v) in enumerate(items)]


def _compare(db_rows, src_tables):
    return mn.compare(mn.tables_from_rows(db_rows), src_tables, True)


def _missing(res):
    return [f["src"] for f in res.findings if f.get("kind") == "missing_cell"]


# (d) two printed amounts in one cell: the first one is read on both sides
def test_pair_cell_reads_first_amount_on_both_sides():
    for cell in ["2,000,000,000 (2,000,000,000)", "1,005,420,627 &cr;(565,351,225)", "45,621,912 +\n(45,621,912)"]:
        assert mn._read_pair(cell) is not None
        assert mn._read_source_cell(cell) == mn._read_pair(cell)
        assert mn._read_db_raw(cell) == mn._read_pair(cell)
    assert mn._read_pair("2,000,000,000 (2,000,000,000)") == 2000000000


def test_pair_read_does_not_take_a_bare_bracket_or_a_single_amount():
    assert mn._read_pair("(2,000,000)") is None
    assert mn._read_pair("2,000,000") is None
    assert mn._read_pair("2,000,000 포함") is None


def test_pair_read_can_be_switched_off():
    mn._MN34_PAIR_READ = False
    try:
        assert mn._read_pair("2,000,000 (2,000,000)") is None
    finally:
        mn._MN34_PAIR_READ = True


# (a) prior-period row block
def test_prior_block_rows_start_at_a_prior_marker_and_end_at_a_current_one():
    grid = [["구분", "당기", "전기"],
            ["전기말", "10% 상승시", "100"],
            ["전기말", "10% 하락시", "200"],
            ["당기말", "10% 상승시", "300"],
            ["전기말 잔액", "x", "5"]]
    assert mn._prior_block_rows(grid) == {1, 2}


def test_header_row_and_prior_word_inside_a_label_do_not_start_a_block():
    grid = [["구분", "당분기말", "전기말"], ["전기말 잔액", "1", "2"]]
    assert mn._prior_block_rows(grid) == set()


def _xml_tables(tmp_path, body, head="<TR><TH>구분</TH><TH>금액</TH></TR>"):
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           f"<TABLE><THEAD>{head}</THEAD><TBODY>{body}</TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "p.xml"
    p.write_text(xml, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(p))
    return {a[0] for t in tables for a in t.amounts}


def test_prior_block_amounts_are_not_read_from_the_source(tmp_path):
    amounts = _xml_tables(tmp_path,
                          "<TR><TD>10% 상승시</TD><TD>5,000,000</TD></TR>"
                          "<TR><TD>전기말</TD><TD>7,000,000</TD></TR>"
                          "<TR><TD>10% 하락시</TD><TD>8,000,000</TD></TR>"
                          "<TR><TD>당기말</TD><TD>9,000,000</TD></TR>",
                          head="<TR><TH>구분</TH><TH>금액</TH></TR>")
    assert 5000000 in amounts and 9000000 in amounts
    assert 7000000 not in amounts and 8000000 not in amounts


def test_prior_block_limit_can_be_switched_off(tmp_path):
    mn._MN34_PRIOR_ROW_BLOCKS = False
    try:
        amounts = _xml_tables(tmp_path, "<TR><TD>전기말</TD><TD>7,000,000</TD></TR>",
                              head="<TR><TH>구분</TH><TH>금액</TH></TR>")
    finally:
        mn._MN34_PRIOR_ROW_BLOCKS = True
    assert 7000000 in amounts


# (c) similar label in another table of the same basis
def test_label_like_accepts_equal_contained_and_similar_labels_only():
    assert mn._label_like("토지", "토지")
    assert mn._label_like("토지", "토지(투자)")
    assert mn._label_like("현금및현금성자산", "현금성자산및현금")          # shares the bigrams of one phrase
    assert not mn._label_like("미수금", "선수금")
    assert not mn._label_like("합계", "합계")                             # generic total never proves a pairing


def test_same_amount_under_a_similar_label_elsewhere_is_no_missing_cell():
    src = _src([(5000000, "매출채권", 0, False), (13200, "토지(투자)", 1, False), (7000000, "대여금", 0, False)])
    db = _rows(1, [("매출채권", 5000000), ("대여금", 7000000)]) + _rows(2, [("토지", 13200), ("기타", 99000)])
    res = _compare(db, [src, _src([(13200, "토지", 1, False), (99000, "기타", 1, False)])])
    assert 13200 not in _missing(res)


def test_same_amount_under_a_different_label_elsewhere_is_still_missing():
    src = _src([(5000000, "매출채권", 0, False), (13200, "미수금", 1, False), (7000000, "대여금", 0, False)])
    db = _rows(1, [("매출채권", 5000000), ("대여금", 7000000)]) + _rows(2, [("선수금", 13200), ("기타", 99000)])
    res = _compare(db, [src, _src([(13200, "선수금", 1, False), (99000, "기타", 1, False)])])
    assert 13200 in _missing(res)


# (b) innermost label normalised on both sides
def test_equal_innermost_label_in_another_table_is_no_missing_cell_even_with_a_path_label():
    src = _src([(5000000, "매출채권", 0, False), (13200, "기타>미수금", 1, False), (7000000, "대여금", 0, False)])
    db = _rows(1, [("매출채권", 5000000), ("대여금", 7000000)]) + _rows(2, [("상위>미수금", 13200), ("기타", 99000)])
    res = _compare(db, [src, _src([(13200, "기타>미수금", 1, False), (99000, "기타", 1, False)])])
    assert 13200 not in _missing(res)


# mn39: a '전기' row under a rowspan category is a prior-period row (the loader drops it, R411-c)
def test_mn39_prior_marker_under_a_rowspan_category_is_read_from_the_own_grid(tmp_path):
    body = ("<TR><TD ROWSPAN='2'>판매보증충당부채</TD><TD>당분기</TD><TD>100,000</TD></TR>"
            "<TR><TD>전기</TD><TD>115,584</TD></TR>")
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           f"<TABLE><THEAD><TR><TH>구분</TH><TH>기간</TH><TH>금액</TH></TR></THEAD><TBODY>{body}</TBODY></TABLE>"
           "</SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "p.xml"
    p.write_text(xml, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(p))
    amounts = {a[0] for t in tables for a in t.amounts}
    assert 100000 in amounts and 115584 not in amounts
