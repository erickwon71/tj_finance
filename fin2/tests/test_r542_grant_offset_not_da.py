"""R542: the offset of a government grant against depreciation is not the D&A of the period."""
from types import SimpleNamespace

import pytest

from fin2.layer3.note_da import _note_da_canonicals_from_rows
from parser.common import note_labels as nl


def _row(seq, order, label, won):
    return SimpleNamespace(section_path="24. 현금흐름표", table_seq=seq, row_order=order, col_index=0, col_label="당기",
                           label_raw=label, value_won=won)


# 00114154 20140813000081 notes 24.1 / 24.2 (the non-cash table is printed first)
ROWS = [_row(4076, 0, "건설중인자산의 유형자산 대체", 2_207_000_000), _row(4076, 1, "정부보조금의 감가상각비 차감", 72_000_000),
        _row(4078, 0, "퇴직급여", 1_676_000_000), _row(4078, 1, "감가상각비", 3_032_000_000)]


def test_the_real_depreciation_table_is_chosen():
    assert _note_da_canonicals_from_rows(ROWS, "FY", True) == ({nl.DEPRECIATION: 3_032_000_000}, "cf_note")


def test_switch_off_gives_the_old_pick(monkeypatch):
    monkeypatch.setattr(nl, "_R542_GRANT_OFFSET", False)
    assert _note_da_canonicals_from_rows(ROWS, "FY") == {nl.DEPRECIATION: 72_000_000}


@pytest.mark.parametrize("label,hit", [
    ("정부보조금과 감가상각비 상계", True), ("정부보조금과 무형자산상각비 상계", True), ("국고보조금 감가상각비 차감", True),
    ("정부보조금감가상각비 차감", True), ("비현금거래>정부보조금의 감가상각비 차감", True),
    ("감가상각비(정부보조금 포함)", False), ("감가상각(정부보조금 상계후)", False), ("감가상각비(국고보조금 상계액)", False),
    ("감가상각비", False), ("정부보조금", False), (None, False)])
def test_only_the_offset_line_itself(label, hit):
    assert nl.is_grant_offset(label) is hit


def test_transfer_of_depreciation_is_not_the_total():
    # 00175623 20140530000633 notes 2-30 (1) and (2)
    rows = [_row(82, 0, "유형자산 감가상각비 중 게임매출원가 대체액", 66_545_000), _row(82, 1, "무형자산 상각비 중 게임매출원가 대체액", 282_269_000),
            _row(83, 0, "감가상각비", 165_820_000), _row(83, 1, "무형자산상각비", 319_559_000)]
    assert _note_da_canonicals_from_rows(rows, "FY") == {nl.DEPRECIATION: 165_820_000, nl.AMORTIZATION: 319_559_000}


@pytest.mark.parametrize("label,hit", [
    ("유형자산상각비의 개발비 대체", True), ("감가상각비의 선급금(건설중인자산) 대체", True), ("감가상각비에서 개발비로의 계정대체", True),
    ("감가상각비", False), ("감가상각비(대체 포함)", False), ("감소(상각, 폐기 및 대체)", False), ("건설중인자산의 본계정 대체", False), (None, False)])
def test_transfer_label(label, hit):
    assert nl.is_da_transfer(label) is hit
