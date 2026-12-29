"""R481 (2026-12-29): a sibling table pair captioned by the bare year ('① 2021년' / '② 2020년').

대우건설 20220321000645: the '② 2020년' tables were stored as current.
Run: pytest fin2/tests/test_r481_prior_year_caption.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import report_lines as rl  # noqa: E402


@pytest.fixture(autouse=True)
def _switch_on(monkeypatch):
    monkeypatch.setattr(rl, "_R481_PRIOR_YEAR_CAPTION", True)


def _table(a, b, head=("건물", "토지"), last="다라"):
    return (f"<TABLE><TR><TH>구분</TH><TH>{head[0]}</TH><TH>{head[1]}</TH></TR><TR><TD>가나</TD><TD>{a}</TD><TD>{b}</TD></TR>"
            f"<TR><TD>{last}</TD><TD>{a}</TD><TD>{b}</TD></TR></TABLE>")


def _count(tmp_path, first="① 2021년", second="② 2020년", fy=2021, **second_table):
    p = tmp_path / "n.xml"
    p.write_text("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>"
                 f"<P>{first}</P>{_table('5,555', '6,666')}<P>{second}</P>{_table('1,111', '2,222', **second_table)}"
                 "</SECTION-2></SECTION-1></BODY></DOCUMENT>", encoding="utf-8")
    lines = rl.extract_report_lines(p, rcept_no="29990101000010", corp_code="99000010",
                                    report_fiscal_year=fy, report_fiscal_period="FY", include_notes=True)
    return len({l.value_won or l.value_raw for l in lines if l.statement == "note" and (l.value_won or l.value_raw)})


@pytest.mark.parametrize("first, second", [
    ("① 2021년", "② 2020년"), ("(1) 2021년", "(2) 2020년"), ("- 2021년 1분기", "- 2020년 1분기"),
    ("내역은 다음과 같습니다. ① 2021년 (단위: 천원)", "② 2020년 (단위: 천원)"),
])
def test_previous_year_table_is_dropped(tmp_path, first, second):
    assert _count(tmp_path, first, second) == 2


def test_switch_restores_the_table(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "_R481_PRIOR_YEAR_CAPTION", False)
    assert _count(tmp_path) == 4


@pytest.mark.parametrize("kwargs", [
    {"first": "내역은 다음과 같습니다."},          # no current-year sibling
    {"first": "① 2020년"},                          # the same year twice
    {"second": "② 2019년"},                         # not the previous year
    {"second": "② 2020년 부여분"},                  # the year does not end the caption
    {"second": "2020년"},                           # no numbering mark
    {"fy": 2022},                                   # neither is the filing's year
    {"head": ("건물", "기계")},                     # another table shape
    {"last": "당기말"},                             # a current-period row
    {"head": ("2020년", "2021년")},                 # the header prints the filing's year
])
def test_other_tables_are_kept(tmp_path, kwargs):
    assert _count(tmp_path, **kwargs) == 4
