"""R533 - a foreign amount printed with a unit word, a footnote mark or a won amount beside it ends the note header too."""
import pytest
from lxml import etree

from fin2.extract import report_lines as rl
from fin2.extract.units import ColumnUnits


def _table(*rows):
    body = "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows)
    return etree.fromstring(f"<TABLE><TBODY>{body}</TBODY></TABLE>")


# DB하이텍 20240327001130 consolidated table 304 (단위 : 백만원)
COLLATERAL = _table(
    ("", "한국산업은행"),
    ("담보제공자산", "토지, 건물 및 기계장치 (*)"),
    ("담보설정액, 외화", "USD 24,000천미불"),
    ("담보설정액", "210,000"),
    ("채무금액, 담보설정", "68,500"),
)


@pytest.mark.parametrize("cell", [
    "USD 24,000천미불", "USD 2,500,000(*)", "(*)USD 24,000", "(주1) USD 75,700,000", "USD 1,200,000 / 매도",
    "매수 USD 205,142 매도 USD 15,000", "100,100,000 39,090,489 USD 28,500,000", "JPY 13,226,000,000USD 39,992,000 77,800,000",
    "4,076,450 (USD 3,500천불 상당액)", "41,022(USD 37,320)92,014 (JPY 10,000)11,617 (DEM 17,000)105,000", "621(EUR 485,629)",
    "USD 14,564,152 (21,681,652천원)", "USD 2,500,000,00", "USD 18,000,00.00", "OMR 1,530,000", "JPY 2,500,000+ 약 JPY 300,000"])
def test_cell_prints_only_amounts(cell):
    assert rl.is_foreign_amount_with_tail_cell(cell)


@pytest.mark.parametrize("cell", [
    "", "-", "USD", "외화금액(USD)", "4,000,000", "4,000,000(*)", "(단위: 천USD)", "FRN 외화사채 USD10,000,000", "SIGHT(USD 13,000)",
    "변동금리 외화사모사채(액면금액 USD 30,000,000)", "USD 1,968 (USD/KRW)", "1,304.40 ~ 1,458.00 KRW/USD", "USD 300,000 담보",
    "보증금액은 USD 1,500,000 입니다.", "이집트 SCA 35,000Ton Floating Dock"])
def test_cell_that_may_title_a_column(cell):
    assert not rl.is_foreign_amount_with_tail_cell(cell)


def _labels():
    grid, n_header, offset, width = rl._grid_header_split(COLLATERAL, note=True)
    return grid, n_header, offset, rl._label_dict_from_header(grid[:n_header], n_header, offset, width)


def test_won_rows_below_are_read_in_the_table_unit(monkeypatch):
    grid, n_header, offset, labels = _labels()
    assert (n_header, offset, labels[0]) == (2, 1, "한국산업은행>토지, 건물 및 기계장치 (*)")
    assert ColumnUnits.from_declaration("(단위 : 백만원)", labels).multiplier(0) == 1_000_000
    rows = rl._grid_body_rows(COLLATERAL, grid, n_header, offset, blank_first_label_fallback=True)
    assert [(r.account_name, r.amounts[0]) for r in rows[1:]] == [("담보설정액", 210_000), ("채무금액, 담보설정", 68_500)]
    monkeypatch.setattr(rl, "_R533_FOREIGN_CELL_WITH_TAIL", False)
    _, n_header, _, labels = _labels()
    assert n_header == 3
    assert ColumnUnits.from_declaration("(단위 : 백만원)", labels).multiplier(0) is None


def test_first_row_and_statement_tables_are_not_touched():
    table = _table(("구분", "USD 1,000,000(*)"), ("차입금", "1,200,000"))
    assert rl._grid_header_split(table, note=True)[1] == 1
    assert rl._grid_header_split(COLLATERAL)[1] == 3
