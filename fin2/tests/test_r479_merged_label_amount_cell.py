"""R479: an amount merged over 'currency | amount' (ROWSPAN label | COLSPAN=2 amount) is the amount column's value."""
from lxml import etree

from fin2.extract import report_lines as rl

_TABLE = """<TABLE><TBODY>
<TR><TH>보증회사</TH><TH COLSPAN="2">지급보증액</TH><TH>보증내역</TH></TR>
<TR><TD ROWSPAN="3">KEB하나은행</TD><TD>USD</TD><TD>24,634,980</TD><TD ROWSPAN="3">선수금환급</TD></TR>
<TR><TD>EUR</TD><TD>100,000</TD></TR>
<TR><TD COLSPAN="2">1,377,561</TD></TR>
<TR><TD ROWSPAN="2">합계</TD><TD>USD</TD><TD>100,772,043</TD><TD></TD></TR>
<TR><TD COLSPAN="2">6,911,534</TD><TD></TD></TR>
</TBODY></TABLE>"""


def _rows(flag, monkeypatch):
    monkeypatch.setattr(rl, "_R479_MERGED_LABEL_AMOUNT", flag)
    table = etree.fromstring(_TABLE)
    grid, n_header, offset, _width = rl._grid_header_split(table)
    return rl._grid_body_rows(table, grid, n_header, offset, blank_first_label_fallback=True)


def test_r479_merged_amount_is_loaded_under_the_carried_label(monkeypatch):
    got = [(r.account_name, r.amounts[0]) for r in _rows(True, monkeypatch) if r.amounts]
    assert ("KEB하나은행", 1377561) in got
    assert ("합계", 6911534) in got
    assert ("EUR", 100000) in got


def test_r479_off_keeps_the_old_reading(monkeypatch):
    got = [a for r in _rows(False, monkeypatch) for a in r.amounts]
    assert 1377561 not in got and 6911534 not in got


def test_r479_needs_a_text_label_and_the_first_amount_column():
    from parser.xml.table_extractor import GridCell

    def cell(text, col, span=1):
        return GridCell(text=text, grid_row=0, grid_col=col, colspan=span, rowspan=1, inherited=False)

    label = cell("우리은행", 0)
    merged = cell("5,533,973", 1, 2)
    assert rl._merged_label_amount_cell(merged, [label, merged], 2) is merged
    assert rl._merged_label_amount_cell(merged, [merged], 2) is None                       # nothing names the row
    wide = cell("5,533,973", 1, 3)
    assert rl._merged_label_amount_cell(wide, [label, wide], 2) is None                    # reaches a second column
    year = cell("2016", 1, 2)
    assert rl._merged_label_amount_cell(year, [label, year], 2) is None                    # not a grouped amount
    first = cell("5,533,973", 0, 3)
    assert rl._merged_label_amount_cell(first, [first], 2) is None                         # column 0 is the label
