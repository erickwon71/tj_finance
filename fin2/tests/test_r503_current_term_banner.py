"""R503 - a '<제25(당)반기말>' banner row lifts the R462 guard, so the '<제24(전)기말>' block below is not loaded."""
from html import escape

from lxml import etree

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl


def _table(rows):
    body = "".join("<TR>" + "".join(f"<TD>{escape(c)}</TD>" for c in r) + "</TR>" for r in rows)
    return etree.fromstring(f"<TABLE><TBODY>{body}</TBODY></TABLE>")


# 20190814001698 separate: one other table misprints the current term as '제24(당)기', the filing's own term is 25
MISPRINTED = [["구분", "제24(당)기", "제23(전)기"], ["매출", "7,000,000", "8,000,000"]]
ROWS = [["구분", "장부금액", "1년이내"], ["<제25(당)반기말>", "", ""], ["매입채무", "3,838,309", "3,838,309"],
        ["<제24(전)기말>", "", ""], ["매입채무", "2,569,380", "2,569,380"]]


def _extract(rows, monkeypatch):
    other, table = _table(MISPRINTED), _table(rows)
    monkeypatch.setattr(rl, "assign_note_tables_with_titles",
                        lambda root: {rl.SEC_SEP_NOTE: [(other, "1. 개요"), (table, "31. 위험관리")]})
    lines = rl.ReportLineList()
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2019,
                        report_fiscal_period="H1", emit_mark=lines.note_row_marks.append,
                        emit_current_term_table=lines.note_current_term_tables.add)
    ns.scope_extracted_lines(lines)
    return [l.value_raw for l in lines if l.table_seq == 1]


def test_prior_block_under_a_current_term_banner_is_not_loaded(monkeypatch):
    assert _extract(ROWS, monkeypatch) == ["3,838,309", "3,838,309"]


def test_switch_off_keeps_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R503_CURRENT_TERM_BANNER_LIFTS_GUARD", False)
    assert "2,569,380" in _extract(ROWS, monkeypatch)


def test_guard_stays_without_a_current_term_banner(monkeypatch):
    rows = [ROWS[0], ["매입채무", "3,838,309", "3,838,309"], *ROWS[3:]]
    assert "2,569,380" in _extract(rows, monkeypatch)
