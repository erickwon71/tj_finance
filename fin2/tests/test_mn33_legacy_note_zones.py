"""mn33 (R416): the machine reads the note tables of an old-layout document (no note section TITLE; the notes
sit in `XI. 재무제표 등` behind printed marker lines) and does not take a statement table for a note table."""
from fin2.verification import machine_note as mn

_DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P>1. 연결재무제표에 대한 주석</P>
<TABLE><TR><TD>연결 재무상태표 제 37 기</TD></TR><TR><TD>자산</TD><TD>9,999,999</TD></TR></TABLE>
<TABLE><TR><TD>매출채권</TD><TD>5,000,000</TD></TR><TR><TD>대여금</TD><TD>7,000,000</TD></TR></TABLE>
<P>2. 재무제표에 대한 주석</P>
<TABLE><TR><TD>미수금</TD><TD>3,000,000</TD></TR></TABLE>
</SECTION-1>
<SECTION-1><TITLE>XII. 부속명세서</TITLE>
<TABLE><TR><TD>기타</TD><TD>1,111,111</TD></TR></TABLE>
</SECTION-1>
</BODY></DOCUMENT>"""


def _load(tmp_path, switch=True):
    p = tmp_path / "doc.xml"
    p.write_text(_DOC, encoding="utf-8")
    mn._R416_LEGACY_SOURCE = switch
    try:
        return mn.load_source_tables(str(p))
    finally:
        mn._R416_LEGACY_SOURCE = True


def test_legacy_zones_give_note_tables_by_basis(tmp_path):
    tables, found = _load(tmp_path)
    assert found
    assert [(t.basis, [a[0] for a in t.alt_amounts]) for t in tables] == [
        ("consolidated", [5000000, 7000000]), ("separate", [3000000])]


def test_statement_table_and_later_section_are_no_note_table(tmp_path):
    tables, _ = _load(tmp_path)
    vals = {a[0] for t in tables for a in t.alt_amounts}
    assert 9999999 not in vals and 1111111 not in vals


def test_switch_off_reads_nothing(tmp_path):
    tables, found = _load(tmp_path, switch=False)
    assert tables == [] and not found
