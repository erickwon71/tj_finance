"""R454: D&A note tables with asset/function columns and no period word use the single total column; mixed ROU labels are not ROU-only."""
from __future__ import annotations

from types import SimpleNamespace as N

import pytest

from fin2.layer3.note_da import _note_da_canonicals_from_rows
from parser.common import note_labels as nl, note_periods as np


def rows(section, cols, *lines, seq=1):
    return [N(section_path=section, table_seq=seq, row_order=i, col_index=c, col_label=cols[c], label_raw=label, value_won=v)
            for i, (label, vals) in enumerate(lines) for c, v in enumerate(vals) if v is not None]


def test_function_columns_use_the_total():
    # 코렌텍 20200814001101 table 64: column 0 is 제조(매출)원가
    r = rows("29. 비용의 성격별 분류", ["(단위: 천원)>제조(매출)원가", "(단위: 천원)>판매비, 관리비", "(단위: 천원)>합계"],
             ("감가상각비", [445, 2546, 2991]), ("무형자산상각비", [73, 365, 438]))
    assert _note_da_canonicals_from_rows(r, "Q3") == {nl.DEPRECIATION: 2991, nl.AMORTIZATION: 438}


def test_a_blank_first_asset_no_longer_loses_the_row():
    r = rows("7. 유형자산", ["토지", "건물", "합 계"], ("감가상각비", [None, -391, -391]))
    assert _note_da_canonicals_from_rows(r, "FY") == {nl.DEPRECIATION: 391}


def test_period_words_and_ambiguous_tables_are_unchanged(monkeypatch):
    period = rows("7. 유형자산", ["당기", "전기"], ("감가상각비", [10, 20]))
    two = rows("7. 유형자산", ["건물", "합계>취득원가", "합계>장부금액"], ("감가상각비", [1, 2, 3]))
    none = rows("7. 유형자산", ["건물", "비품"], ("감가상각비", [1, 2]))
    on = [np.resolve_periods(x, total_column=True) for x in (period, two, none)]
    monkeypatch.setattr(np, "_R454_TOTAL_COLUMN", False)
    assert on == [np.resolve_periods(x, total_column=True) for x in (period, two, none)]


@pytest.mark.parametrize("label, bucket", [
    ("감가상각비 및 사용권자산 상각비", nl.DEPRECIATION), ("감가상각비(사용권자산상각비 포함)", nl.DEPRECIATION),
    ("감가상각비, 유형자산(사용권자산 포함)", nl.DEPRECIATION), ("감가상각비 및 리스자산상각비", nl.DEPRECIATION),
    ("유형자산,사용권자산 상각비  및 투자부동산상각비", nl.DEPRECIATION),
    ("유무형자산,사용권자산 상각비 및 투자부동산상각비", nl.DA_COMBINED), ("감가상각비(유,무형,사용권자산)", nl.DA_COMBINED),
    ("감가상각, 무형자산 및 사용권자산 상각비", nl.DA_COMBINED),
    # right-of-use only
    ("감가상각비, 사용권자산", nl.DEPRECIATION_ROU), ("사용권자산의 감가상각비(매출원가 및 관리비에 포함)", nl.DEPRECIATION_ROU),
    ("감가상각비, 사용권자산>감가상각비, 사용권자산, 토지", nl.DEPRECIATION_ROU), ("감가상각비(사용권자산 감가상각비)", nl.DEPRECIATION_ROU),
    ("감가상각비>사용권자산감가상각비", nl.DEPRECIATION_ROU), ("사용권자산상각비", nl.DEPRECIATION_ROU),
    ("상각비(유/무형리스자산)", nl.DEPRECIATION_ROU), ("사용권자산감가상각비(정부보조금포함)", nl.DEPRECIATION_ROU)])
def test_mixed_right_of_use_labels(label, bucket):
    assert nl.classify_da_label(label, mixed_rou=True) == bucket


def test_mixed_labels_count_as_complete_in_the_cash_flow_note_only():
    ppe = rows("7. 유형자산", ["합계"], ("감가상각비", [302]), seq=1)
    label = "감가상각비(사용권자산상각비 포함)"
    sga = rows("25. 판매비와관리비", ["당기"], (label, [12]), seq=2)
    assert _note_da_canonicals_from_rows(ppe + sga, "FY") == {nl.DEPRECIATION: 302}
    cf = rows("34. 현금흐름표", ["당기"], (label, [310]), seq=3)
    assert _note_da_canonicals_from_rows(ppe + sga + cf, "FY") == {nl.DEPRECIATION: 310}


def test_a_two_level_total_is_read_when_it_is_the_only_one():
    r = rows("10. 유형자산", ["(단위: 천원)>건물>취득원가:", "(단위: 천원)>구축물>취득원가:", "(단위: 천원)>합 계>취득원가:"], ("감가상각비", [-521, -100, -621]))
    assert _note_da_canonicals_from_rows(r, "Q3") == {nl.DEPRECIATION: 621}


def test_total_column_of_a_small_note_does_not_fill_in_for_missing_ppe():
    r = rows("12. 투자부동산", ["토지", "건물", "합계"], ("감가상각", [None, -48, -48]))
    land = rows("11. 유형자산", ["토지", "합계"], ("취득", [5, 5]), seq=2)
    assert _note_da_canonicals_from_rows(r, "FY") == {} == _note_da_canonicals_from_rows(r + land, "FY")
    both = rows("13. 유형자산 및 투자부동산", ["토지", "건물", "합계"], ("감가상각", [None, -48, -48]))
    assert _note_da_canonicals_from_rows(both, "FY") == {nl.DEPRECIATION: 48}


def test_cash_flow_note_in_the_wrong_unit_is_skipped():
    cf = rows("34. 현금흐름표", ["당분기"], ("감가상각비 및 사용권자산상각비", [2_455_223_520_000]), seq=1)
    nature = rows("29. 비용의 성격별 분류", ["당분기>누적"], ("감가상각비", [2_371_377_000]), seq=2)
    assert _note_da_canonicals_from_rows(cf + nature, "Q3") == {nl.DEPRECIATION: 2_371_377_000}


def test_a_plain_cash_flow_line_is_never_skipped_for_its_size():
    cf = rows("34. 현금흐름표", ["당분기"], ("감가상각비", [64_152_124_000]), seq=1)
    sga = rows("25. 판매비와관리비", ["당분기>누적"], ("감가상각비", [28_321_000]), seq=2)
    assert _note_da_canonicals_from_rows(cf + sga, "Q3") == {nl.DEPRECIATION: 64_152_124_000}
