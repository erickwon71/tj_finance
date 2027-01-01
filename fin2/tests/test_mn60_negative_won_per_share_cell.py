"""mn60 (2026-12-20): a bracketed negative before the own unit ('(1,797)원/주') is a per-share amount cell, not a row label."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fin2.verification.machine_note as mn  # noqa: E402


@pytest.mark.parametrize("cell", ["446원/주", "1,193 원/주", "(89원/주)", "(1,797)원/주", "(1,737) 원 / 주"])
def test_won_per_share_cells(cell):
    assert mn._WON_PER_SHARE_CELL.search(cell)


@pytest.mark.parametrize("cell", ["기본주당이익(손실)", "원/주", "(단위: 원/주)", "주식수"])
def test_labels_are_not_amount_cells(cell):
    assert not mn._WON_PER_SHARE_CELL.search(cell)


def test_tool_version():
    assert int(mn.TOOL_VERSION.removeprefix("mn")) >= 60      # a lower bound: pinning the exact value broke at each later bump


@pytest.mark.parametrize("label,skipped", [
    ("기본주당손익", True), ("희석주당이익(손실)", True), ("주당 배당금", True),
    ("보통주 희석주당이익 계산에 사용된 가중평균유통보통주식수", False),
    ("기본주당순이익을 계산하기 위한 보통주식수", False), ("매출액", False),
])
def test_source_side_share_count_rows_are_compared(label, skipped):
    assert mn._per_share_label_skipped(label) is skipped


def test_source_side_switch_off(monkeypatch):
    monkeypatch.setattr(mn, "_MN60_SOURCE_SHARE_COUNT_ROW", False)
    assert mn._per_share_label_skipped("기본주당순이익을 계산하기 위한 보통주식수") is True
