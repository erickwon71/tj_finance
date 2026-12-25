"""R296-d - a stacked row (R296) is still split line by line when one of its cells is wrapped in a plain
<SPAN>...</SPAN> (20180330000152 separate table 54: one wrapped cell kept the whole row from being split)."""
from __future__ import annotations

import parser.xml.dart_xml_parser as dp
from fin2.extract.report_lines import extract_report_lines
from fin2.tests.test_r296_stacked_row_is_split_by_line import HEAD, TAIL, STACKED

SPANNED = STACKED.replace('<TD ALIGN="RIGHT">&cr;101,259,961&cr;-&cr;101,259,961&cr;&cr;140,641,247&cr;-&cr;140,671,247</TD></TR>',
                          '<TD ALIGN="RIGHT"><SPAN>&cr;101,259,961&cr;-&cr;101,259,961&cr;&cr;140,641,247&cr;-&cr;140,671,247</SPAN></TD></TR>')
TAGGED = SPANNED.replace("<SPAN>", "<B>").replace("</SPAN>", "</B>")


def _rows(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000001", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {(l.label_raw.strip(), l.col_index): l.value_won for l in lines if l.statement == "note"}


def test_plain_span_cell_does_not_block_the_split(tmp_path):
    assert SPANNED != STACKED
    got = _rows(tmp_path, SPANNED)
    assert got[("수익>금융수익", 2)] == 101259961 and got[("비용>소계", 2)] == 140671247


def test_other_markup_still_blocks_the_split(tmp_path):
    got = _rows(tmp_path, TAGGED)
    assert ("수익>금융수익", 2) not in got


def test_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_R296D_PLAIN_SPAN", False)
    assert ("수익>금융수익", 2) not in _rows(tmp_path, SPANNED)
