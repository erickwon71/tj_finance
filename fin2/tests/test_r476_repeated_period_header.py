"""R476 / mn89 - a period header row repeated in the table body opens and closes the prior-period block."""
import pytest
from lxml import etree

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.verification import machine_note as mn


@pytest.mark.parametrize("label, cells, expected", [
    ("", ["전기말", "전기말", "전기", ""], 1),
    (None, ["전기말"], 1),
    ("구분", ["전기말"], 1),
    ("2013년", ["전기", "전기말"], 1),
    ("", ["당분기말", "당분기"], ns.BANNER_CLOSE_MARK),
    ("구 분", ["당기말", "전기말"], ns.BANNER_CLOSE_MARK),
    ("", ["전기말", "장부금액"], None),
    ("", ["전기말", "1,000"], None),
    ("취득시기", ["전기"], None),
    ("구분", ["당기손익"], None),
    ("", ["", ""], None),
])
def test_repeated_period_header(label, cells, expected):
    assert ns.repeated_period_header(label, cells) == expected


def test_corner_text_counts_as_header_label():
    assert ns.repeated_period_header("거래처", ["전기말"]) is None
    assert ns.repeated_period_header("거래처", ["전기말"], ["거래처"]) == 1


def _table(rows):
    body = "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows)
    return etree.fromstring(f"<TABLE><TBODY>{body}</TBODY></TABLE>")


def _extract(rows, monkeypatch):
    table = _table(rows)
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_CONSOL_NOTE: [(table, "10. 관계기업")]})
    lines = rl.ReportLineList()
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2014,
                        report_fiscal_period="Q3", emit_mark=lines.note_row_marks.append)
    ns.scope_extracted_lines(lines)
    return [(l.label_raw, l.row_order, l.value_raw) for l in lines if l.col_index == 0]


ROWS = [["회사명", "유동자산", "매출액"], ["", "당분기말", "당분기"], ["갑", "314,162", "1,100"], ["을", "203,195", "1,200"],
        ["", "전기말", "전기"], ["갑", "366,834", "1,300"], ["을", "125,574", "1,400"]]


def test_prior_block_below_a_blank_label_header_is_not_loaded(monkeypatch):
    assert [r[:2] for r in _extract(ROWS, monkeypatch)] == [("갑", 0), ("을", 1)]


def test_switch_off_keeps_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R476_REPEATED_PERIOD_HEADER", False)
    assert len(_extract(ROWS, monkeypatch)) == 4


def test_current_header_ends_the_block(monkeypatch):
    rows = ROWS + [["", "당분기말", "당분기"], ["병", "111,111", "1,500"]]
    assert [r[:2] for r in _extract(rows, monkeypatch)] == [("갑", 0), ("을", 1), ("병", 4)]


def test_machine_reads_the_labelled_repeat():
    grid = [["구분", "당기말"], ["갑", "314,162"], ["구분", "전기말"], ["갑", "366,834"], ["구분", "당기말"], ["을", "1,000"]]
    assert mn._prior_block_rows(grid) == {2, 3}


def test_machine_reads_the_blank_label_repeat():
    grid = [["회사명", "유동자산"], ["", "당분기말"], ["갑", "314,162"], ["", "전기말"], ["갑", "366,834"],
            ["", "당분기말"], ["을", "1,000"]]
    assert mn._prior_block_rows(grid) == {3, 4}


def test_machine_item_row_is_no_header():
    assert mn._prior_block_rows([["구분", "당기말"], ["갑", "314,162"], ["취득시기", "전기"], ["을", "1,000"]]) == set()
