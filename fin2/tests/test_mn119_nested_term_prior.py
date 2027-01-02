"""mn119 - a prior fiscal term printed beside a rowspan category opens a prior block over its own rows."""
from fin2.verification import machine_note as mn


def _xml(prior_term: str, current_term: str) -> str:
    return f"""<DOCUMENT><SECTION-2><TITLE>5. 재무제표 주석</TITLE><TABLE><TBODY>
<TR><TD COLSPAN="3">구분</TD><TD>수준1</TD><TD>합계</TD></TR>
<TR><TD ROWSPAN="4">매도가능금융자산</TD><TD ROWSPAN="2">{current_term}</TD><TD>유동</TD><TD>-</TD><TD></TD></TR>
<TR><TD>비유동</TD><TD>9,059,140</TD><TD>9,059,140</TD></TR>
<TR><TD ROWSPAN="2">{prior_term}</TD><TD>유동</TD><TD>-</TD><TD></TD></TR>
<TR><TD>비유동</TD><TD>9,022,110</TD><TD>9,022,110</TD></TR>
<TR><TD COLSPAN="3">당기손익인식금융자산</TD><TD>7,000,000</TD><TD>7,000,000</TD></TR>
</TBODY></TABLE></SECTION-2></DOCUMENT>"""


def _amounts(tmp_path, monkeypatch, on, xml):
    monkeypatch.setattr(mn, "_MN119_NESTED_TERM_PRIOR", on)
    path = tmp_path / "x.xml"
    path.write_text(xml, encoding="utf-8")
    tables, found = mn.load_source_tables(str(path))
    assert found
    return sorted({a[0] for a in tables[0].amounts})


def test_prior_term_block_is_left_out_and_ends_with_the_term_cell(tmp_path, monkeypatch):
    xml = _xml("제 21(전)기", "제 22(당)기")
    assert _amounts(tmp_path, monkeypatch, True, xml) == [7000000, 9059140]


def test_switch_off_keeps_the_old_reading(tmp_path, monkeypatch):
    monkeypatch.setattr("fin2.extract.note_scope._R535_TERM_PERIOD_CELL", False)      # the shared test reads this table too
    xml = _xml("제 21(전)기", "제 22(당)기")
    assert _amounts(tmp_path, monkeypatch, False, xml) == [7000000, 9022110, 9059140]


def test_term_without_a_current_counterpart_opens_nothing(tmp_path, monkeypatch):
    xml = _xml("제 21(전)기", "국내")
    assert _amounts(tmp_path, monkeypatch, True, xml) == [7000000, 9022110, 9059140]
