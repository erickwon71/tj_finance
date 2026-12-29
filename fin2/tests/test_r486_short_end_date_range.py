"""R486 - a period column whose end date has no year ('전기초 | 2016.01.01~12.31') is no label part of the balance row."""
from __future__ import annotations

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _loaded(tmp_path):
    def tr(*c):
        return "<TR>" + "".join(f"<TD>{x}</TD>" for x in c) + "</TR>"

    def total(label, days, amount):
        return f'<TR><TD COLSPAN="4">{label}</TD><TD>{days}</TD><TD>{amount}</TD></TR>'
    # the shape of 20180402004183 tables 273 / 287
    head = "<THEAD><TR>" + "".join(f"<TH>{x}</TH>" for x in (
        "구분", "기간", "유통보통주식수", "무상증자 요소&cr;조정후 주식수", "일수", "가중평균&cr;유통보통주식수")) + "</TR></THEAD>"
    body = ("<P>(2) 가중평균유통보통주식수</P><P>(단위: 주)</P><TABLE>" + head + "<TBODY>"
            + tr("전기초", "2016.01.01~12.31", "1,100", "1,120", "366", "1,150") + total("전기말 합계", "366", "1,300")
            + tr("당기초", "2017.01.01~11.09", "2,100", "2,120", "313", "2,150")
            + tr("유상증자", "2017.11.10~12.31", "2,200", "2,220", "52", "2,250") + total("당기말 합계", "365", "2,300")
            + "</TBODY></TABLE>\n")
    p = tmp_path / "r.xml"
    p.write_text(HEAD + body + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                 report_fiscal_year=2017, report_fiscal_period="FY", include_notes=True)
    return {l.value_raw for l in lines if l.statement == "note" and l.value_raw}


def test_only_the_current_block_is_loaded(tmp_path):
    assert _loaded(tmp_path) == {"2,100", "2,120", "313", "2,150", "2,200", "2,220", "52", "2,250", "365", "2,300"}


def test_switch_off_is_the_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R486_SHORT_END_DATE_RANGE", False)
    assert {"1,100", "1,150", "1,300"} <= _loaded(tmp_path)


@pytest.mark.parametrize("label, kind", [
    ("전기초>2016.01.01~12.31", ns.PRIOR_OPEN),
    ("당기초>2017.01.01 ~ 11.09", ns.CURRENT_OPEN),
    ("전기말>취득원가", None),
    ("당기말>3.7~4.6", None),                                       # a rate range is no date
    ("당기말>농협은행(주)>2018.11.29~12.31>2019.2.7~3.18", None),   # an item row of a period block (20190401004960)
    ("2016.01.01~12.31", None),
])
def test_labels(label, kind):
    assert ns.balance_row_kind(label) == kind
