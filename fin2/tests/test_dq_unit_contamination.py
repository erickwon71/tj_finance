"""The unit_contamination assertion judges columns with the loader's own rules (fin2/extract/units.py)."""
from __future__ import annotations

import sys
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from dq_assertions import contaminated_rows  # noqa: E402

Row = namedtuple("Row", "rcept_no table_seq col_index col_label unit_source adecimal label_raw")


def _row(col_label, unit_source="declared", adecimal=-3, label_raw="합계"):
    return Row("20260101000001", 1, 0, col_label, unit_source, adecimal, label_raw)


def test_won_equivalent_row_in_a_currency_column_is_clean():
    assert contaminated_rows([_row("당기말>USD", label_raw="외화금융자산, 원화환산금액")], set()) == []
    flagged = [_row("당기말>USD", label_raw="외화금융자산, 외화금액"), _row("외화금액(USD)", label_raw="원화환산액")]
    assert contaminated_rows(flagged, set()) == flagged


def test_amount_columns_the_old_regex_flagged_are_clean():
    rows = [_row("연체된 일수>계"), _row("누적수익"), _row("3개월이하>당기말>0.00%"),
            _row("파생상품 계약 유형>이자율 관련>파생상품 유형>스왑계약")]
    assert contaminated_rows(rows, set()) == []


def test_ratio_share_and_currency_columns_are_flagged():
    rows = [_row("지분율(%)"), _row("주식수"), _row("계약금액(USD)")]
    assert contaminated_rows(rows, set()) == rows


def test_cell_with_its_own_won_unit_is_exempt():
    assert contaminated_rows([_row("주당 발행금액", "non_monetary", 0)], set()) == []


def test_rate_word_column_is_flagged_when_it_prints_a_rate():
    row = _row("자산>매매목적>이자율")
    assert contaminated_rows([row], set()) == []
    assert contaminated_rows([row], {(row.rcept_no, row.table_seq, row.col_index)}) == [row]
