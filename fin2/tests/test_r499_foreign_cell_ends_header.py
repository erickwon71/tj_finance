"""R499 - a note row that prints only foreign amounts ends the header; it is no header row itself."""
import pytest
from lxml import etree

from fin2.extract import report_lines as rl


def _table(*rows):
    body = "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows)
    return etree.fromstring(f"<TABLE><TBODY>{body}</TBODY></TABLE>")


# 태양금속공업 20220630000614 separate table 71 (guarantees)
GUARANTEE = _table(
    ("구 분", "보 증 금 액", "비고"),
    ("연대태양금속", "$2,000,000\n$3,000,000", "지급보증"),
    ("India", "$9,100,000\n$1,300,000", "지급보증"),
    ("(주)프라이맥스", "4,000,000", "지급보증"),
    ("North America", "$6,868,594", "지급보증"),
)


@pytest.mark.parametrize("cell", [
    "$6,868,594", "$2,000,000$3,000,000", "USD2,000,000\nUSD3,000,000", "USD 4,306,630.00", "(EUR 1,200천)", "US$ 2,400,000",
    "2,000,000USD", "CNH 40,000", "PKR 1,302,675,176", "DM        2,670,000", "111,583,264,388(VND)", "USD 1,000,000 / JPY 2,000,000"])
def test_foreign_amount_cell(cell):
    assert rl.is_foreign_amount_cell(cell)


@pytest.mark.parametrize("cell", [
    "", "-", "USD", "외화금액(USD)", "4,000,000", "USD 300,000 담보", "2020", "(단위: 천USD)", "FY 2,020,000", "ABC 1,000,000"])
def test_not_a_foreign_amount_cell(cell):
    assert not rl.is_foreign_amount_cell(cell)


def test_header_stops_before_the_foreign_rows(monkeypatch):
    _, n_header, offset, _ = rl._grid_header_split(GUARANTEE, note=True)
    assert (n_header, offset) == (1, 1)
    monkeypatch.setattr(rl, "_R499_FOREIGN_CELL_ENDS_HEADER", False)
    assert rl._grid_header_split(GUARANTEE, note=True)[1] == 3


def test_statement_tables_are_not_touched():
    assert rl._grid_header_split(GUARANTEE)[1] == 3


def test_first_row_stays_the_header():
    table = _table(("구분", "USD 1,000,000", "USD 2,000,000"), ("차입금", "1,200,000", "2,400,000"))
    assert rl._grid_header_split(table, note=True)[1] == 1


def test_a_blank_in_a_row_given_back_does_not_move_the_value_columns():
    # 20150331001635: '국민은행 외 | 제품하자보증 | (blank) | USD583,985.20'
    table = _table(("제공자", "내용", "수혜자", "금액"), ("국민은행 외", "제품하자보증", "", "USD583,985.20"),
                   ("기술신용보증기금", "차입금지급보증", "우리은행", "2,250,000"))
    _, n_header, offset, _ = rl._grid_header_split(table, note=True)
    assert (n_header, offset) == (1, 3)


def test_labels_and_foreign_amounts_of_the_rows_given_back():
    grid, n_header, offset, width = rl._grid_header_split(GUARANTEE, note=True)
    labels = rl._label_dict_from_header(grid[:n_header], n_header, offset, width)
    assert labels[0] == "보 증 금 액"
    rows = rl._grid_body_rows(GUARANTEE, grid, n_header, offset, blank_first_label_fallback=True)
    assert [r.account_name for r in rows] == ["연대태양금속", "India", "(주)프라이맥스", "North America"]
    fx = rl.extract_fx_cell(rows[0].raw_amounts[0], label=rows[0].account_name, col_label=labels[0])
    assert [int(x.amount_printed) for x in fx] == [2_000_000, 3_000_000]
