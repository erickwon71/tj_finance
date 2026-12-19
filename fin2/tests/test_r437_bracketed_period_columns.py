"""R437 - a column path led by a bracketed period caption ('<전기>', '[전기말]') is a prior-period column (R411)."""
import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines


@pytest.mark.parametrize("label,rank", [
    ("<전기>>(단위: 백만원)>취득", 1), ("<전기말>>x", 1), ("<전 기 말>>x", 1), ("[전기]>x", 1), ("(전기)>x", 1),
    ("<전분기>>x", 1), ("<전반기>>(단위: 천원)>합계", 1), ("<전기>>(단위: 백만원)>당기초", 1),
    # a bracketed CURRENT caption is not read (it may head a table with both periods), the later word decides
    ("<당기>>x", None), ("<당분기>>x", None), ("<당반기말>>x", None), ("<당기>>(단위: 백만원)>전기", 1),
    ("<당기>>(단위: 백만원)>당기", 0),
    ("전기>x", 1), ("당기>x", 0),
    ("[단위 : 천원]>x", None), ("[금융자산]>구분", None), ("<당기손익-공정가치측정금융자산>>x", None), ("", None), (None, None),
])
def test_period_rank(label, rank):
    assert ns.period_rank(label) == rank


def test_prior_flag():
    assert ns.is_prior_period_label("<전기>>(단위: 백만원)>취득") is True
    assert ns.is_prior_period_label("<당기>>(단위: 백만원)>취득") is False


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R437_BRACKETED_PERIOD", False)
    assert ns.period_rank("<전기>>(단위: 백만원)>취득") is None


XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>투자부동산의 변동내역은 다음과 같습니다.</P>
<P>(단위 : 백만원)</P>
<TABLE><THEAD>
<TR><TH COLSPAN="3">&lt;당기&gt;</TH></TR>
<TR><TH>구분</TH><TH>당기초</TH><TH>취득</TH></TR>
</THEAD><TBODY>
<TR><TD>토지</TD><TD>111,111</TD><TD>222,222</TD></TR>
<TR><TD>건물</TD><TD>333,333</TD><TD>444,444</TD></TR>
</TBODY></TABLE>
<P>(단위 : 백만원)</P>
<TABLE><THEAD>
<TR><TH COLSPAN="3">&lt;전기&gt;</TH></TR>
<TR><TH>구분</TH><TH>전기초</TH><TH>취득</TH></TR>
</THEAD><TBODY>
<TR><TD>토지</TD><TD>555,555</TD><TD>666,666</TD></TR>
<TR><TD>건물</TD><TD>777,777</TD><TD>888,888</TD></TR>
</TBODY></TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000003",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_prior_caption_table_not_loaded(tmp_path):
    rows = _rows(tmp_path)
    got = {l.value_won for l in rows if l.value_won is not None}
    assert 111_111_000_000 in got and 444_444_000_000 in got
    assert not got & {555_555_000_000, 666_666_000_000, 777_777_000_000, 888_888_000_000}
    assert not any((l.col_label or "").startswith("<전기") for l in rows)


def test_prior_caption_table_loaded_when_switch_off(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R437_BRACKETED_PERIOD", False)
    got = {l.value_won for l in _rows(tmp_path) if l.value_won is not None}
    # the old leak: the '전기초' column is filtered by its own word, the other prior columns stay
    assert 666_666_000_000 in got and 555_555_000_000 not in got
