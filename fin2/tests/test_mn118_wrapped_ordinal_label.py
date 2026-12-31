"""mn118 - a label wrapped after its leading ordinal ('2' / '우선주...') is a label, not the amount 2."""
from fin2.verification import machine_note as mn

_LABEL = """2
우선주희석주당순이익(단위:원)"""
_XML = f"""<DOCUMENT><SECTION-2><TITLE>5. 재무제표 주석</TITLE><TABLE><TBODY>
<TR><TD>구분</TD><TD>당분기</TD><TD>전분기</TD></TR>
<TR><TD>조정액</TD><TD>(198,720)</TD><TD>(124,013)</TD></TR>
<TR><TD>{_LABEL}</TD><TD>1,015</TD><TD>1,210</TD></TR>
</TBODY></TABLE></SECTION-2></DOCUMENT>"""


def _amounts(tmp_path, monkeypatch, on):
    monkeypatch.setattr(mn, "_MN118_WRAPPED_ORDINAL_LABEL", on)
    path = tmp_path / "x.xml"
    path.write_text(_XML, encoding="utf-8")
    tables, found = mn.load_source_tables(str(path))
    assert found
    return [a[0] for a in tables[0].amounts]


def test_wrapped_ordinal_label_row_is_judged_by_its_label(tmp_path, monkeypatch):
    assert _amounts(tmp_path, monkeypatch, True) == [-198720]        # the '주당' row is skipped, like the DB side


def test_switch_off_keeps_the_old_reading(tmp_path, monkeypatch):
    assert _amounts(tmp_path, monkeypatch, False) == [-198720, 1015]


def test_ordinal_label_is_no_amount_cell():
    assert mn._read_source_cell(_LABEL) is None
    assert mn._read_source_cell("2,500") == 2500
