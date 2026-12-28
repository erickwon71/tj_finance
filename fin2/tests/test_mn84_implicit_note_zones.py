"""mn84 (R416-c on the machine side): an old-layout document with no printed note marker line still has note tables
on the source side - the numbered note heading right after the statements opens the zone, as the loader reads it."""
from fin2.verification import machine_note as mn


def _doc(body):
    return ('<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>'
            f"{body}</SECTION-1></BODY></DOCUMENT>")


_STATEMENT = ("<TABLE><TR><TD>재무상태표 제 30 기 1분기말 2014.03.31 현재</TD></TR></TABLE>"
              "<TABLE><TR><TD>자산</TD><TD>9,999,999</TD></TR></TABLE>")
_NOTE = "<TABLE><TR><TD>보통예금</TD><TD>5,000,000</TD></TR><TR><TD>합계</TD><TD>7,000,000</TD></TR></TABLE>"


def _load(tmp_path, body, switch=True):
    p = tmp_path / "doc.xml"
    p.write_text(_doc(body), encoding="utf-8")
    mn._MN84_IMPLICIT_ZONES = switch
    try:
        return mn.load_source_tables(str(p))
    finally:
        mn._MN84_IMPLICIT_ZONES = True


def test_implicit_zone_gives_note_tables_without_the_statements(tmp_path):
    tables, found = _load(tmp_path, _STATEMENT + "<P>1. 일반사항</P>" + _NOTE)
    assert found
    assert [(t.basis, [a[0] for a in t.alt_amounts]) for t in tables] == [("separate", [5000000, 7000000])]


def test_printed_line_break_before_the_heading(tmp_path):
    tables, found = _load(tmp_path, _STATEMENT + "<P>&amp;cr;2. 재무제표 작성기준</P>" + _NOTE)
    assert found and len(tables) == 1


def test_other_numbered_heading_opens_no_zone(tmp_path):
    tables, found = _load(tmp_path, _STATEMENT + "<P>3. 대손충당금 설정현황</P>" + _NOTE)
    assert tables == [] and not found


def test_document_without_a_note_heading_reads_nothing(tmp_path):
    tables, found = _load(tmp_path, _STATEMENT + _NOTE)
    assert tables == [] and not found


def test_switch_off_reads_nothing(tmp_path):
    tables, found = _load(tmp_path, _STATEMENT + "<P>1. 일반사항</P>" + _NOTE, switch=False)
    assert tables == [] and not found
