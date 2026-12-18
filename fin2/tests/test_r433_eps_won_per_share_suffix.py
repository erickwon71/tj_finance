"""R433 (2026-12-18): a cell printing its own unit as '원/주' ('1,193원/주') is read like R149 '1,193원'.

Before the fix parse_amount returned None, so the whole EPS row of the note table was dropped
(모다이노칩 20141127000528 note 29). Run: pytest fin2/tests/test_r433_eps_won_per_share_suffix.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from parser.common.amount_normalizer import parse_amount  # noqa: E402


def test_won_per_share_suffix_is_read_as_won():
    assert parse_amount("446원/주", 1) == 446
    assert parse_amount("1,193원/주 ", 1) == 1193
    assert parse_amount("1,193 원/주", 1) == 1193
    assert parse_amount("(89원/주)", 1) == -89
    assert parse_amount("(2,564)원/주", 1) == -2564


def test_table_multiplier_is_not_applied():
    assert parse_amount("1,193원/주", 1_000_000) == 1193
    assert parse_amount("1,193원/주", 1_000) == 1193


def test_other_forms_unchanged():
    assert parse_amount("2,564원", 1_000_000) == 2564
    assert parse_amount("1,234천원", 1) is None
    assert parse_amount("1,193원/kg", 1) is None
    assert parse_amount("1,193", 1) == 1193


def test_mn57_won_per_share_cells_do_not_become_the_per_share_label(tmp_path):
    """The source side skips a '주당' row; before mn57 the '446원/주' cell was read as the row label, so the skip failed."""
    import fin2.verification.machine_note as mn
    body = ("<TR><TD>보통주 당기 순이익</TD><TD>5,028,657,068</TD><TD>13,825,596,243</TD></TR>"
            "<TR><TD>기본 보통주 주당이익</TD><TD>1,193원/주</TD><TD>1,193원/주</TD></TR>")
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           f"<TABLE><THEAD><TR><TH>구분</TH><TH>당분기</TH><TH>누적</TH></TR></THEAD><TBODY>{body}</TBODY></TABLE>"
           "</SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "p.xml"
    p.write_text(xml, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(p))
    amounts = {a[0] for t in tables for a in t.amounts}
    assert 13825596243 in amounts and 1193 not in amounts
