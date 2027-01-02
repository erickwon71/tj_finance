"""R543: an expense-by-nature table filed under another heading is recognised by its rows and its total."""
from types import SimpleNamespace

import pytest

from fin2.layer3 import note_da as nd
from parser.common import note_labels as nl


def _row(title, seq, order, label, won, col="당기", ci=0):
    return SimpleNamespace(section_path=title, table_seq=seq, row_order=order, col_index=ci, col_label=col, label_raw=label, value_won=won)


def _nature(title, seq=80, total=1_000):
    return [_row(title, seq, 0, "재고자산의 변동", -50), _row(title, seq, 1, "원재료 사용액", 600), _row(title, seq, 2, "종업원급여", 300),
            _row(title, seq, 3, "감가상각비", 90), _row(title, seq, 4, "무형자산상각비", 10), _row(title, seq, 5, "기타비용", 50),
            _row(title, seq, 6, "합 계", total)]


SGA = [_row("22. 판매비와관리비", 70, 0, "급여", 100), _row("22. 판매비와관리비", 70, 1, "감가상각비", 7)]
FULL = {nl.DEPRECIATION: 90, nl.AMORTIZATION: 10}


@pytest.mark.parametrize("title", ["23. 영업이익 및 영업외손익", "5. 재무제표 주석", "26. 법인세비용"])
def test_table_under_another_heading_beats_the_sga_share(title):
    assert nd._note_da_canonicals_from_rows(SGA + _nature(title), "FY", True, opex=1_005) == (FULL, "nature_note")


def test_total_must_match_revenue_minus_operating_income():
    for opex in (1_200, None, 0, -5):
        assert nd._note_da_canonicals_from_rows(SGA + _nature("23. 영업이익"), "FY", True, opex=opex) == ({nl.DEPRECIATION: 7}, "sga_note")


def test_never_lowers_the_other_notes():
    sga = [_row("22. 판매비와관리비", 70, 0, "감가상각비", 500)]
    assert nd._note_da_canonicals_from_rows(sga + _nature("23. 영업이익"), "FY", opex=1_000) == {nl.DEPRECIATION: 500}


def test_complete_cash_flow_note_stays_first():
    cf = [_row("30. 현금흐름표", 90, 0, "감가상각비", 88)]
    assert nd._note_da_canonicals_from_rows(cf + _nature("23. 영업이익"), "FY", True, opex=1_000) == ({nl.DEPRECIATION: 88}, "cf_note")


def test_sga_table_without_inventory_rows_is_no_nature_table():
    rows = [r for r in _nature("23. 영업이익") if "재고" not in r.label_raw and "원재료" not in r.label_raw]
    assert nd._note_da_canonicals_from_rows(rows, "FY", opex=1_000) == {}


def test_interim_reads_the_cumulative_column():
    rows = []
    for r in _nature("23. 영업이익"):
        rows += [_row(r.section_path, 80, r.row_order, r.label_raw, r.value_won // 2, "당반기>3개월", 0),
                 _row(r.section_path, 80, r.row_order, r.label_raw, r.value_won, "당반기>누적", 1)]
    assert nd._note_da_canonicals_from_rows(rows, "H1", opex=1_000) == FULL


def test_switch_off(monkeypatch):
    monkeypatch.setattr(nd, "_R543_NATURE_BY_CONTENT", False)
    assert nd._note_da_canonicals_from_rows(_nature("23. 영업이익"), "FY", opex=1_000) == {}
