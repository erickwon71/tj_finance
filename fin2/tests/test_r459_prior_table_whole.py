"""R459 (2026-12-27): a table named prior by the line above it is prior as a whole.

HLB바이오스텝 20230515002065 table 66 kept the value column that prints no header of its own, and 케이티앤지
20220516002604 table 40 kept every column but '전분기분양수익' because the header named a prior period.
Run: pytest fin2/tests/test_r459_prior_table_whole.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402

UNIT = "<TABLE><TR><TD>(단위 : 천원)</TD></TR></TABLE>"
# the last value column has no header text (the header row is one cell short of the body)
NO_HEADER_COL = ("<P>&lt;전분기&gt;</P>" + UNIT +
                 "<TABLE><TR><TH>구 분</TH><TH>기 초</TH><TH>증가</TH><TH></TH></TR>"
                 "<TR><TD>건물</TD><TD>1,111</TD><TD>2,222</TD><TD>3,333</TD></TR>"
                 "<TR><TD>합 계</TD><TD>4,444</TD><TD>5,555</TD><TD>6,666</TD></TR></TABLE>")
PRIOR_HEADER = ("<P>② 전분기</P>" + UNIT +
                "<TABLE><TR><TH>구 분</TH><TH>총분양예정액</TH><TH>전분기분양수익</TH></TR>"
                "<TR><TD>아파트</TD><TD>1,111</TD><TD>2,222</TD></TR>"
                "<TR><TD>합 계</TD><TD>4,444</TD><TD>5,555</TD></TR></TABLE>")
CURRENT_HEADER = PRIOR_HEADER.replace("총분양예정액", "당분기말")


def _values(tmp_path, body):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"{body}</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000005", corp_code="99000005",
                                 report_fiscal_year=2014, report_fiscal_period="Q1", include_notes=True)
    return sorted(l.value_won for l in lines if l.statement == "note" and l.value_won is not None)


def test_column_without_header_is_prior_too(tmp_path):
    assert _values(tmp_path, NO_HEADER_COL) == []


def test_header_naming_only_a_prior_point_still_wins_while_r459b_is_off(tmp_path):
    assert 1_111_000 in _values(tmp_path, PRIOR_HEADER)


def test_r459b_header_naming_only_a_prior_point_agrees_with_the_caption(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R459B_PRIOR_HEADER_AGREES", True)
    assert _values(tmp_path, PRIOR_HEADER) == []
    assert 1_111_000 in _values(tmp_path, CURRENT_HEADER)


def test_switch_off_restores_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R459_PRIOR_TABLE_WHOLE", False)
    assert 3_333_000 in _values(tmp_path, NO_HEADER_COL)
