"""R435 step 4: the notes of an attached report are stored under the body filing with note_lines.source_doc = the attachment
number; a body reload keeps them, the body's own notes of the same basis replace them, their table meta survives body
reloads. SQLite in-memory, production Postgres untouched."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from fin2.extract.report_lines import (ATT_TABLE_SEQ_BASE, ReportLineRow, att_table_seq, store_attachment_report_tables,
                                       store_note_lines, store_report_tables)

RCEPT = "20150327000866"
_COLS = ("corp_code rcept_no report_fiscal_year report_fiscal_period statement basis row_order depth node_role table_seq "
         "label_raw col_index col_label context_fiscal_year period_kind is_cumulative value_won value_raw adecimal "
         "unit_source header_hint source_ref context_raw value_exact").split()


@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE note_lines (id INTEGER PRIMARY KEY, " + ", ".join(f"{c} {'INTEGER' if c in ('table_seq','row_order','depth','col_index') else 'TEXT'}" for c in _COLS) + ", source_doc INTEGER)"))
        conn.execute(text("""CREATE TABLE report_tables (rcept_no TEXT, statement TEXT, basis TEXT, table_seq INTEGER,
            table_title TEXT, section_path TEXT, unit_decl_raw TEXT, declared_unit INTEGER, unit_kind TEXT,
            unit_inherited INTEGER, parsed_at TEXT, currency TEXT, PRIMARY KEY (rcept_no, statement, basis, table_seq))"""))
    with Session(engine) as s:
        _fx_table(s)
        yield s


def _row(basis: str, table_seq: int = 3, label: str = "현금") -> ReportLineRow:
    return ReportLineRow(
        corp_code="00541437", rcept_no=RCEPT, report_fiscal_year=2014, report_fiscal_period="FY", statement="note",
        basis=basis, section_path="6. 현금및현금성자산", table_seq=table_seq, row_order=0, depth=0, node_role="P",
        label_raw=label, col_index=0, col_label=None, context_fiscal_year=None, period_kind=None, is_cumulative=None,
        value_won=1000, value_raw="1,000", adecimal=0, unit_source="declared", currency=None, unit_decl_raw="(단위: 원)",
        header_hint=None, source_ref=None, context_raw=None)


def _q(session, sql="SELECT basis, table_seq, source_doc FROM note_lines ORDER BY source_doc, basis, table_seq"):
    return [tuple(r) for r in session.execute(text(sql))]


def test_attachment_rows_carry_source_doc_and_shifted_table_seq(session):
    n = store_note_lines(session, RCEPT, [_row("consolidated", 3)], source_doc=2)
    assert n == 1 and _q(session) == [("consolidated", 2 * ATT_TABLE_SEQ_BASE + 3, 2)]
    assert att_table_seq(2, None) is None


def test_body_reload_keeps_attachment_rows(session):
    store_note_lines(session, RCEPT, [_row("consolidated", 3)], source_doc=1)
    store_note_lines(session, RCEPT, [_row("separate", 0)])                 # body: separate notes only
    store_note_lines(session, RCEPT, [_row("separate", 0), _row("separate", 1)])      # body reloaded
    assert _q(session) == [("separate", 0, None), ("separate", 1, None), ("consolidated", ATT_TABLE_SEQ_BASE + 3, 1)]


def test_body_carrying_the_basis_replaces_the_attachment_rows(session):
    store_note_lines(session, RCEPT, [_row("consolidated", 3)], source_doc=1)
    store_note_lines(session, RCEPT, [_row("separate", 0)], source_doc=2)
    store_note_lines(session, RCEPT, [_row("consolidated", 0)])             # the body now prints its consolidated notes
    assert _q(session) == [("consolidated", 0, None), ("separate", 2 * ATT_TABLE_SEQ_BASE, 2)]


def test_attachment_reload_replaces_only_that_attachment(session):
    store_note_lines(session, RCEPT, [_row("consolidated", 3)], source_doc=1)
    store_note_lines(session, RCEPT, [_row("separate", 5)], source_doc=2)
    store_note_lines(session, RCEPT, [_row("consolidated", 4), _row("consolidated", 5)], source_doc=1)
    assert [r[1:] for r in _q(session)] == [(ATT_TABLE_SEQ_BASE + 4, 1), (ATT_TABLE_SEQ_BASE + 5, 1), (2 * ATT_TABLE_SEQ_BASE + 5, 2)]


def test_attachment_table_meta_survives_body_meta_reloads(session):
    store_attachment_report_tables(session, RCEPT, [_row("consolidated", 3)], 1)
    store_report_tables(session, RCEPT, [_row("separate", 0)], scope="all")
    store_report_tables(session, RCEPT, [_row("separate", 0)], scope="note")
    metas = _q(session, "SELECT basis, table_seq, section_path FROM report_tables ORDER BY table_seq")
    assert ("consolidated", ATT_TABLE_SEQ_BASE + 3, "6. 현금및현금성자산") in metas and ("separate", 0, "6. 현금및현금성자산") in metas


# ── foreign amounts (note_fx_amounts) of attachment cells ─────────────────────────────────────────────────────────
from fin2.extract.fx_amounts import NoteFxRow, ReportLineList                                   # noqa: E402
from fin2.extract.report_lines import store_note_fx_amounts                                       # noqa: E402


def _fx_table(session):
    session.execute(text("""CREATE TABLE note_fx_amounts (id INTEGER PRIMARY KEY, rcept_no TEXT, corp_code TEXT,
        report_fiscal_year INTEGER, report_fiscal_period TEXT, basis TEXT, table_seq INTEGER, row_order INTEGER,
        col_index INTEGER, seq INTEGER, currency TEXT, amount_printed TEXT, declared_scale INTEGER, evidence TEXT, printed TEXT)"""))


def _fx(basis, table_seq, cur="USD"):
    from types import SimpleNamespace as NS
    return NoteFxRow(rcept_no=RCEPT, corp_code="c", report_fiscal_year=2014, report_fiscal_period="FY", basis=basis, table_seq=table_seq,
                     row_order=0, col_index=0, fx=NS(seq=0, currency=cur, amount_printed=5, declared_scale=1, evidence="e", printed="p"))


def _fxq(session):
    return [tuple(r) for r in session.execute(text("SELECT basis, table_seq, currency FROM note_fx_amounts ORDER BY table_seq, currency"))]


def test_attachment_fx_rows_are_shifted_and_survive_body_reload(session):
    store_note_fx_amounts(session, RCEPT, [_fx("consolidated", 3)], source_doc=1)
    store_note_fx_amounts(session, RCEPT, [_fx("separate", 0, "EUR")])
    store_note_fx_amounts(session, RCEPT, [_fx("separate", 1, "JPY")])                       # body reload
    assert _fxq(session) == [("separate", 1, "JPY"), ("consolidated", ATT_TABLE_SEQ_BASE + 3, "USD")]
    store_note_fx_amounts(session, RCEPT, [_fx("consolidated", 3, "CNY")], source_doc=1)    # attachment reload replaces its own
    assert _fxq(session) == [("separate", 1, "JPY"), ("consolidated", ATT_TABLE_SEQ_BASE + 3, "CNY")]


def test_body_carrying_the_basis_drops_the_attachment_fx_rows(session):
    store_note_lines(session, RCEPT, [_row("consolidated", 3)], source_doc=1)
    store_note_fx_amounts(session, RCEPT, [_fx("consolidated", 3)], source_doc=1)
    store_note_lines(session, RCEPT, [_row("consolidated", 0)])
    assert _fxq(session) == []


def test_store_note_lines_passes_the_attachment_fx_list(session):
    lines = ReportLineList([_row("consolidated", 3)])
    lines.note_fx = [_fx("consolidated", 3)]
    store_note_lines(session, RCEPT, lines, source_doc=2)
    assert _fxq(session) == [("consolidated", 2 * ATT_TABLE_SEQ_BASE + 3, "USD")]
