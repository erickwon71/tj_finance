"""R411-c: note rows under a prior-period ROW marker ('전기말' ...) are not loaded (current block only)."""
from types import SimpleNamespace

from fin2.extract.note_scope import prior_row_block_keys, row_marker, scope_extracted_lines


def _row(basis, seq, order, label, col=0):
    return SimpleNamespace(statement="note", basis=basis, table_seq=seq, row_order=order, label_raw=label,
                           col_index=col, col_label="취득원가", section_path="3. 투자자산")


def test_row_marker_words():
    assert row_marker("전기말") == 1
    assert row_marker("전 기 말 :") == 1
    assert row_marker("당분기말") == 0
    assert row_marker("전기말 잔액") is None
    assert row_marker("합계") is None


def test_prior_block_runs_until_next_current_marker():
    lines = [_row("c", 1, 0, "당분기말"), _row("c", 1, 1, "합계"), _row("c", 1, 2, "전기말"),
             _row("c", 1, 3, "합계"), _row("c", 1, 4, "당분기말"), _row("c", 1, 5, "합계")]
    assert prior_row_block_keys(lines) == {("c", 1, 2), ("c", 1, 3)}


def test_tables_and_bases_do_not_share_state():
    lines = [_row("c", 1, 0, "전기말"), _row("c", 2, 0, "합계"), _row("s", 1, 0, "합계")]
    assert prior_row_block_keys(lines) == {("c", 1, 0)}


def test_scope_extracted_lines_drops_the_prior_block_only():
    lines = [_row("c", 1, 0, "당분기말"), _row("c", 1, 1, "전기말"), _row("c", 1, 2, "합계")]
    assert scope_extracted_lines(lines) == 2
    assert [l.label_raw for l in lines] == ["당분기말"]


def test_marker_is_the_first_segment_of_a_hierarchical_label():
    assert row_marker("전기말>자산>현금및현금성자산") == 1
    assert row_marker("당반기말>자산>현금") == 0
    assert row_marker("자산>전기말") is None


# R411-d: the marker row prints only dashes, so it has no line; the extractor reports it as a mark
def test_marker_row_without_lines_still_opens_the_prior_block():
    lines = [_row("c", 1, 1, "기초 잔액"), _row("c", 1, 2, "보험수익"),
             _row("c", 1, 4, "기초 잔액"), _row("c", 1, 5, "보험수익")]
    marks = [("c", 1, 3, 1)]                     # row 3 = '전반기>기초>보험계약자산' (all dashes)
    assert prior_row_block_keys(lines, marks) == {("c", 1, 3), ("c", 1, 4), ("c", 1, 5)}
    assert prior_row_block_keys(lines, []) == set()


def test_current_marker_without_lines_closes_the_prior_block():
    lines = [_row("c", 1, 1, "전기말"), _row("c", 1, 2, "합계"), _row("c", 1, 4, "합계")]
    marks = [("c", 1, 3, 0)]
    assert prior_row_block_keys(lines, marks) == {("c", 1, 1), ("c", 1, 2)}


def test_extractor_reports_marks_and_drops_the_prior_block_of_the_insurer_table():
    import os
    import pytest
    p = "raw_report/KOSPI/00112332_미래에셋생명/half/2024/20240814004148.xml"
    if not os.path.exists(p):
        pytest.skip("source file not available")
    from fin2.extract.report_lines import extract_report_lines
    ls = extract_report_lines(p, rcept_no="20240814004148", corp_code="00112332",
                              report_fiscal_year=2024, report_fiscal_period="H1", include_notes=True)
    rows = sorted({l.row_order for l in ls if l.statement == "note" and l.basis == "consolidated"
                   and l.table_seq == 48})
    assert rows and max(rows) <= 17
