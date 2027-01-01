"""mn128 - the note machine reads one amount split over two SPANs as one amount (R532)."""
from fin2.verification import machine_note as mn

DOC = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<TABLE><TBODY>
<TR><TD>구분</TD><TD>담보설정금액</TD></TR>
<TR><TD>토지</TD><TD><SPAN>36,400</SPAN>
<SPAN>,000</SPAN>&amp;cr;USD 4,500,000</TD></TR>
</TBODY></TABLE>
</SECTION-2></BODY></DOCUMENT>
"""


def _amounts(tmp_path):
    p = tmp_path / "doc.xml"
    p.write_text(DOC, encoding="utf-8")
    tables, found = mn.load_source_tables(str(p))
    assert found
    return [a[0] for t in tables for a in t.amounts]


def test_split_amount_is_one_amount(tmp_path):
    got = _amounts(tmp_path)
    assert 36_400_000 in got and 36_400 not in got


def test_switch_off_keeps_the_front_piece(tmp_path, monkeypatch):
    monkeypatch.setattr(mn, "_MN128_SPAN_SPLIT_AMOUNT", False)
    assert 36_400_000 not in _amounts(tmp_path)
