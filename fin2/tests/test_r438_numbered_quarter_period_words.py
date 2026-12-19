"""R438 - numbered quarter words ('당3분기', '전3분기', '전년동기') are period words (R411)."""
import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines


@pytest.mark.parametrize("label,rank", [
    ("전3분기>누적", 1), ("전1분기>x", 1), ("전2분기>x", 1), ("전4분기>x", 1), ("전3분기말>x", 1), ("전1분기초>x", 1),
    ("전3분기누적>x", 1), ("전3분기(검토받지아니함)>x", 1), ("전1분기매출액>x", 1),
    ("전년동기>x", 1), ("전년동분기>x", 1), ("전년동반기>x", 1), ("전 년 동 기>x", 1), ("전년동기(제22기)>x", 1),
    ("<전1분기>>(단위: 천원)>기 초", 1), ("<전3분기>>(단위: 천원)>취 득", 1), ("[전년동기]>x", 1),
    ("당3분기>3개월", 0), ("당1분기>x", 0), ("당2분기>x", 0), ("당3분기말>x", 0), ("당3분기누적>x", 0), ("당 3 분 기>x", 0),
    # the first period word of the path decides
    ("당3분기>x>전3분기", 0), ("전3분기>x>당3분기", 1),
    # not period words
    ("전동기>x", None), ("전동기및발전기등>x", None), ("3분기>x", None), ("분기말>x", None), ("1분기말>x", None),
    # unchanged older words
    ("전분기>x", 1), ("당분기>x", 0), ("전기말>x", 1), ("당기>x", 0),
])
def test_period_rank(label, rank):
    assert ns.period_rank(label) == rank


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R438_NUMBERED_QUARTER", False)
    assert ns.period_rank("전3분기>누적") is None
    assert ns.period_rank("당3분기>3개월") is None


XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>부문별 매출 (단위 : 백만원)</P>
<TABLE><THEAD>
<TR><TH>구분</TH><TH>당3분기</TH><TH>전3분기</TH></TR>
</THEAD><TBODY>
<TR><TD>국내매출</TD><TD>111,111</TD><TD>222,222</TD></TR>
<TR><TD>해외매출</TD><TD>333,333</TD><TD>444,444</TD></TR>
</TBODY></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000004", corp_code="99000004",
                                 report_fiscal_year=2024, report_fiscal_period="Q3", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_prior_quarter_column_not_loaded(tmp_path):
    got = {l.value_won for l in _rows(tmp_path) if l.value_won is not None}
    assert {111_111_000_000, 333_333_000_000} <= got
    assert not got & {222_222_000_000, 444_444_000_000}


def test_prior_quarter_column_loaded_when_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R438_NUMBERED_QUARTER", False)
    got = {l.value_won for l in _rows(tmp_path) if l.value_won is not None}
    assert 222_222_000_000 in got
