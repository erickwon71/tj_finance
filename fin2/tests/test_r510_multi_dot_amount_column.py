"""R510: a column that prints a multi-dot amount ('1.600.000') is not part of the note label region."""
from lxml import etree

from fin2.extract import report_lines as rl


def _table(*rows):
    body = "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in row) + "</TR>" for row in rows)
    return etree.fromstring(f"<TABLE><TBODY>{body}</TBODY></TABLE>")


HEADER = ("담보제공자산", "장부금액", "담보설정금액", "관련 금액")
PLEDGE = _table(HEADER, ("현금및현금성자산", "1.600.000", "1,600,000", "1,589,835"))


def test_multi_dot_column_is_an_amount_column(monkeypatch):
    assert rl._grid_header_split(PLEDGE, note=True)[2] == 1
    monkeypatch.setattr(rl, "_R510_MULTI_DOT_AMOUNT_COLUMN", False)
    assert rl._grid_header_split(PLEDGE, note=True)[2] == 2


def test_row_keeps_its_name_and_the_dot_cell_stays_valueless():
    grid, n_header, offset, _ = rl._grid_header_split(PLEDGE, note=True)
    rows = rl._grid_body_rows(PLEDGE, grid, n_header, offset)
    assert [r.account_name for r in rows] == ["현금및현금성자산"]
    assert rows[0].amounts[0] is None                  # R446: no guessing which dot is a separator
    assert rows[0].amounts[1:3] == [1_600_000, 1_589_835]


def test_dotted_date_is_still_a_label():
    table = _table(HEADER, ("차입금", "2016.01.01", "1,600,000", "1,589,835"))
    assert rl._grid_header_split(table, note=True)[2] == 2


def test_body_statement_path_is_unchanged():
    assert rl._grid_header_split(PLEDGE)[2] == 2
