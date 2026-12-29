"""mn99 - the superset reading keeps the blank-first-cell rows the loader loads (R295-b '합 계' in a value cell)."""
from fin2.verification import machine_note as mn

_XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE>3. 재무제표 주석</TITLE>
<TABLE><TBODY>
<TR><TD>구  분</TD><TD>일  자</TD><TD>적  수</TD></TR>
<TR><TD></TD><TD>2022-04-01</TD><TD>1,474,472,636</TD></TR>
<TR><TD></TD><TD>합  계</TD><TD>1,500,172,636</TD></TR>
</TBODY></TABLE>
</SECTION-1></BODY></DOCUMENT>
"""


def _alt_amounts(tmp_path, monkeypatch, on):
    monkeypatch.setattr(mn, "_MN99_LOADED_BLANK_FIRST_ROW", on)
    path = tmp_path / "doc.xml"
    path.write_text(_XML, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(path))
    return {a[0] for t in tables for a in t.alt_amounts}


def test_total_row_is_kept(tmp_path, monkeypatch):
    amounts = _alt_amounts(tmp_path, monkeypatch, True)
    assert 1500172636 in amounts
    assert 1474472636 not in amounts          # a detail row under the blank cell stays dropped (mn24)


def test_switch_off_keeps_old_reading(tmp_path, monkeypatch):
    assert 1500172636 not in _alt_amounts(tmp_path, monkeypatch, False)
