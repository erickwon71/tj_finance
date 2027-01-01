"""R528 - a cell stacking grouped amounts with a short-number or dash line, or with the line break lost after a closing
bracket, is no column title (20190515002204 separate note table 63: the first data row vanished into the header)."""
import pytest

import fin2.extract.report_lines as rl
from fin2.extract.report_lines import extract_report_lines

XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>환위험 관리 (단위: 천원)</P>
<TABLE><THEAD><TR><TH ROWSPAN="2">과 목</TH><TH COLSPAN="2">당분기말</TH><TH COLSPAN="2">전기말</TH></TR>
<TR><TH>외화금액</TH><TH>원화금액</TH><TH>외화금액</TH><TH>원화금액</TH></TR></THEAD><TBODY>
<TR><TD>현금및현금성자산</TD><TD>JPY 95,194,883&cr;USD 19.14&cr;EUR 5,890.30</TD><TD>{cell}</TD>
<TD>JPY 117,822,556&cr;USD 19.14&cr;EUR 5,890.30</TD><TD>{cell}</TD></TR>
<TR><TD>단기차입금</TD><TD>JPY 80,000,000</TD><TD>822,592</TD><TD>JPY 80,000,000</TD><TD>810,544</TD></TR>
</TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path, cell):
    p = tmp_path / "n.xml"
    p.write_text(XML.replace("{cell}", cell), encoding="utf-8")
    return [l for l in extract_report_lines(p, rcept_no="29990101000003", corp_code="99000001", report_fiscal_year=2024,
                                            report_fiscal_period="FY", include_notes=True) if l.statement == "note"]


@pytest.mark.parametrize("cell", ["978,832&cr;22&cr;7,524", "16,000,000&cr;(180,933)&cr;10,293,442&cr;(12,584,762)"])
def test_first_row_is_kept_and_labels_are_clean(tmp_path, monkeypatch, cell):
    got = _rows(tmp_path, cell)
    first = [l for l in got if l.label_raw.startswith("현금및현금성자산")]
    assert any(cell.split("&cr;")[0] in (l.value_raw or "") for l in first)
    assert not any(cell.split("&cr;")[0] in (l.col_label or "") for l in got)
    monkeypatch.setattr(rl, "_R528_SHORT_LINES_END_HEADER", False)
    old = _rows(tmp_path, cell)
    assert not [l for l in old if l.label_raw.startswith("현금및현금성자산")]
    assert any(cell.split("&cr;")[0] in (l.col_label or "") for l in old)


@pytest.mark.parametrize("text,want", [
    ("978,832\n22\n7,524", True),
    ("5,616,845\n2,000,000\n-\n37,446,201\n-", True),
    ("16,000,000\n(180,933)10,293,442\n(12,584,762)", True),
    ("1,860,069,485 1,113,611,422 -- 3,325,000,000\n-", True),
    ("1,000 - 2,000", False),            # a range title
    ("1,000-2,000", False),
    ("1,000\n~\n2,000", False),
    ("978,832\n22", False),              # one grouped amount: R291-b decides
    ("2019\n1,234\n5,678", False),       # a year
    ("1,234 22 5,678", False),           # one line: 22 may be a footnote number
    ("1,2345,678", False),
    ("당기말\n1,234\n5,678", False),
    ("", False),
])
def test_cell_shapes(text, want):
    assert rl._is_stacked_number_lines(text) is want
