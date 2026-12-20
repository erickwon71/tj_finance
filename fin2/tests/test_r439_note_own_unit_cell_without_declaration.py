"""R439 (2026-12-20): a note cell that prints its own '원'/'원/주' unit is read in won even when the table declares no unit.

20150515002556 tables 67/68/78/79 have no unit declaration and print `기본주당이익(손실) | (1,902)원/주`; value_won stayed NULL
and the machine paired the cell with the weighted-average share-count row (issues 1349466, 1353709).
Run: pytest fin2/tests/test_r439_note_own_unit_cell_without_declaration.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402


def _xml(body: str, unit_line: str = "") -> str:
    return ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
            f"{unit_line}<TABLE><TR><TD>구분</TD><TD>당기</TD></TR>{body}</TABLE>"
            "</SECTION-2></SECTION-1></BODY></DOCUMENT>")


def _rows(tmp_path, body, unit_line=""):
    p = tmp_path / "n.xml"
    p.write_text(_xml(body, unit_line), encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000003",
                                 report_fiscal_year=2015, report_fiscal_period="Q1", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def _by_label(rows):
    return {l.label_raw.strip(): l for l in rows}


BODY = ("<TR><TD>기본주당이익(손실)</TD><TD>(1,737)원/주</TD></TR>"
        "<TR><TD>희석주당순이익</TD><TD>537원/주</TD></TR>"
        "<TR><TD>자산총계</TD><TD>15,789</TD></TR>"
        "<TR><TD>판매수수료</TD><TD>1,200원</TD></TR>")


def test_own_unit_cells_are_read_without_table_declaration(tmp_path):
    got = _by_label(_rows(tmp_path, BODY))
    assert got["기본주당이익(손실)"].value_won == -1737 and got["기본주당이익(손실)"].adecimal == 0
    assert got["희석주당순이익"].value_won == 537
    assert got["판매수수료"].value_won == 1200
    # a bare number without a table unit is still not read
    assert got["자산총계"].value_won is None


def test_switch_off_restores_null(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R439_NOTE_OWN_UNIT_CELL_WITHOUT_DECLARATION", False)
    got = _by_label(_rows(tmp_path, BODY))
    assert got["기본주당이익(손실)"].value_won is None and got["기본주당이익(손실)"].value_raw


def test_declared_table_is_unchanged(tmp_path):
    got = _by_label(_rows(tmp_path, BODY, "<P>(단위 : 천원)</P>"))
    assert got["기본주당이익(손실)"].value_won == -1737
    assert got["자산총계"].value_won == 15_789 * 1000


def test_other_units_and_non_money_rows_stay_null(tmp_path):
    body = ("<TR><TD>단가</TD><TD>300원/kg</TD></TR>"
            "<TR><TD>주당 배당금</TD><TD>50원</TD></TR>"
            "<TR><TD>자산총계</TD><TD>15,789</TD></TR>"
            "<TR><TD>부채총계</TD><TD>8,000</TD></TR>"
            "<TR><TD>자본총계</TD><TD>7,789</TD></TR>")
    got = _by_label(_rows(tmp_path, body))
    assert "단가" not in got or got["단가"].value_won is None   # other units are not read (no row, as before)
    assert "주당 배당금" not in got or got["주당 배당금"].value_won is None
    assert got["자산총계"].value_won is None
