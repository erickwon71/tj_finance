"""R467 - a full-width prior-period row swallowed by the header opens a prior block until the first current banner
(지누스 20200814001876 separate table 34: '전기말' cost/amortisation rows under a '당반기' column header)."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>5. 재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"


def _row(*cells):
    return "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"


def _full(text):
    return f'<TR><TD COLSPAN="3">{text}</TD></TR>'


def _values(tmp_path, *trs):
    head = ['<TR><TD ROWSPAN="2">구 분</TD><TD COLSPAN="2">당반기</TD></TR>', _row("산업재산권", "소프트웨어")]
    p = tmp_path / "n.xml"
    p.write_text(HEAD + "<P>(2) 변동 내역 (단위: 천원)</P><TABLE>" + "".join(head + list(trs)) + "</TABLE>\n" + TAIL,
                 encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000009", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="H1", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note"}


PRIOR = [_full("전기말"), _row("취득원가", "374,022", "1,971,660")]
CURRENT = [_full("당반기"), _row("기초금액", "248,531", "1,451,121"),
           _full("당반기말"), _row("취득원가", "440,626", "2,200,605")]


def test_the_prior_block_is_not_loaded(tmp_path):
    assert _values(tmp_path, *PRIOR, *CURRENT) == {248531000, 1451121000, 440626000, 2200605000}


def test_switch_off_loads_it(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_R467_SWALLOWED_PRIOR_BANNER_OPENS_BLOCK", False)
    assert {374022000, 1971660000} <= _values(tmp_path, *PRIOR, *CURRENT)


def test_no_current_banner_no_block(tmp_path):
    got = _values(tmp_path, *PRIOR, _row("기초금액", "248,531", "1,451,121"))
    assert {374022000, 248531000} <= got
