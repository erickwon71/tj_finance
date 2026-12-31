"""mn116 - a bracketed amount wrapped over two lines is no label cell, so the per-share test judges the row label."""
from fin2.verification import machine_note as mn

_LABEL = "가. 현금배당(주당배당금(률))"
_XML = f"""<DOCUMENT><SECTION-2><TITLE>5. 재무제표 주석</TITLE><TABLE><TBODY>
<TR><TD>과목</TD><TD>당기</TD><TD>전기</TD></TR>
<TR><TD>2. 중간배당액</TD><TD>(
17,463)</TD><TD>(52,389)</TD></TR>
<TR><TD>{_LABEL}</TD><TD>(
17,463)</TD><TD>(52,389)</TD></TR>
</TBODY></TABLE></SECTION-2></DOCUMENT>"""


def _amounts(tmp_path, monkeypatch, on):
    monkeypatch.setattr(mn, "_MN116_WRAPPED_AMOUNT_IS_NO_LABEL", on)
    path = tmp_path / "x.xml"
    path.write_text(_XML, encoding="utf-8")
    tables, found = mn.load_source_tables(str(path))
    assert found
    return [a[0] for a in tables[0].amounts]


def test_wrapped_amount_row_is_judged_by_its_label(tmp_path, monkeypatch):
    assert _amounts(tmp_path, monkeypatch, True) == [-17463]          # the '주당' row is skipped, like the DB side


def test_switch_off_keeps_the_old_reading(tmp_path, monkeypatch):
    assert _amounts(tmp_path, monkeypatch, False) == [-17463, -17463]
