"""R423-b - a per-share line ('전기 : 주당 0.0390036') prints no amount but is a text line, not a period banner:
the row below it ('Ⅲ.차기이월미처분이익잉여금', 20220310000996 table 126) must stay a current-period row."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>이익잉여금처분계산서 (단위: 원)</P>
<TABLE>
<TR><TD>과목</TD><TD COLSPAN="2">처분예정일(안)</TD><TD COLSPAN="2">처분확정일</TD></TR>
<TR><TD>2.배당금</TD><TD>898,488,700</TD><TD></TD><TD>919,160,400</TD><TD></TD></TR>
<TR><TD>(주당배당주식수)</TD><TD></TD><TD></TD><TD></TD><TD></TD></TR>
<TR><TD>당기 : 주당 0.0250473</TD><TD></TD><TD></TD><TD></TD><TD></TD></TR>
<TR><TD>전기 : 주당 0.0390036</TD><TD></TD><TD></TD><TD></TD><TD></TD></TR>
<TR><TD>Ⅲ.차기이월미처분이익잉여금</TD><TD></TD><TD>55,457,433,938</TD><TD></TD><TD>40,866,624,311</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000003", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_banner_detection():
    assert ns.body_period_banner("전기 : 주당 0.0390036", ["", ""]) is None
    assert ns.body_period_banner("당기 : 주당 0.0250473", []) is None
    assert ns.body_period_banner("전기말:", ["", ""]) == 1            # plain banners stay
    assert ns.body_period_banner("당3분기말", []) == 0                  # an integer in a banner is fine


def test_row_after_per_share_line_is_kept(tmp_path):
    got = {l.label_raw: l for l in _rows(tmp_path) if "차기이월" in (l.label_raw or "")}
    assert got, "Ⅲ row must be loaded"
    assert any(l.value_won == 55457433938 for l in _rows(tmp_path) if "차기이월" in (l.label_raw or ""))


def test_switch_off_restores_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R423B_PER_SHARE_LINE", False)
    assert ns.body_period_banner("전기 : 주당 0.0390036", []) == 1
