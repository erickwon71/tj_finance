"""R431 - a period banner row with a bracketed printed qualifier ('전기말 (감사받지 아니한 재무제표)') is still a banner row:
the rows below it are the prior block and R411 does not load them (before, the text was longer than the banner limit and the
prior blocks were stored as current; the machine already read the qualifier, mn53)."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"
BODY = ("<P>(2) 손실충당금</P><P>(단위: 천원)</P><TABLE><TR><TD>구분</TD><TD>정상</TD><TD>3개월</TD></TR>"
        "<TR><TD>당기말</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>총 장부금액</TD><TD>262,206,158</TD><TD>116,176,627</TD></TR>"
        "<TR><TD>전기말 (감사받지 아니한 재무제표)</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>총 장부금액</TD><TD>16,938,424</TD><TD>4,759,869</TD></TR>"
        "<TR><TD>전기초 (감사받지 아니한 재무제표)</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>총 장부금액</TD><TD>17,407,424</TD><TD>4,722,248</TD></TR></TABLE>\n")


def _vals(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + BODY + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000007", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note" and l.value_won is not None}


def test_qualified_prior_banners_drop_their_blocks(tmp_path):
    v = _vals(tmp_path)
    assert 262206158000 in v
    assert 16938424000 not in v and 17407424000 not in v


def test_switch_off_keeps_the_old_reading(tmp_path):
    ns._R431_QUALIFIED_BANNER = False
    try:
        v = _vals(tmp_path)
    finally:
        ns._R431_QUALIFIED_BANNER = True
    assert 16938424000 in v


def test_banner_helper():
    assert ns.body_period_banner("전기말 (감사받지 아니한 재무제표)", ()) == 1
    assert ns.body_period_banner("전기 대비 증가(%)", ()) is None
    assert ns.body_period_banner("금융자산(전기말)", ()) is None
