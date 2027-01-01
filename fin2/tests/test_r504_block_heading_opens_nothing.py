"""R504 (2026-12-31): the report's accounting-information block heading opens no note zone when real notes follow it
(오리엔트정공 20140515001594)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import legacy_notes as ln                                   # noqa: E402
from fin2.tests.test_r416c_implicit_note_zones import (                       # noqa: E402
    _body_ids, _note_table, _root, _stmt)


def _zones(tmp_path, body):
    root = _root(tmp_path, body)
    return {k: len(v) for k, v in ln.legacy_note_tables_with_titles(root, _body_ids(root)).items()}


@pytest.mark.parametrize("heading", [
    "1. 회계정보에 관한 사항 가. 대손충당금 설정현황",
    "2. 재무정보에 관한 사항",
])
def test_block_tables_before_the_notes_are_not_read(tmp_path, heading):
    body = (_stmt("") + f"<P>{heading}</P>" + _note_table("매출채권")
            + "<P>2. 재무제표 작성기준</P>" + _note_table("현금"))
    assert list(_zones(tmp_path, body).values()) == [1]


def test_our_company_heading_opens_the_notes(tmp_path):
    body = (_stmt("") + "<P>1. 회계정보에 관한 사항</P>" + _note_table("매출채권")
            + "<P>1. 당사의 개요 " + "설립 " * 200 + "</P>" + _note_table("주주")
            + "<P>2. 재무제표 작성기준</P>" + _note_table("현금"))
    assert list(_zones(tmp_path, body).values()) == [2]


@pytest.mark.parametrize("body_after", [
    "",                                                     # the block carries the notes (브이티 20140515001138)
    "<P>4. 범주별 금융상품</P>",                              # notes without a standard opening (광진실업)
])
def test_without_a_standard_opening_behind_nothing_changes(tmp_path, body_after):
    body = _stmt("") + "<P>1. 회계정보에 관한 사항</P>" + _note_table("매출채권") + body_after
    assert list(_zones(tmp_path, body).values()) == [1]


def test_switch_off_restores_the_old_result(tmp_path):
    body = (_stmt("") + "<P>1. 회계정보에 관한 사항</P>" + _note_table("매출채권")
            + "<P>2. 재무제표 작성기준</P>" + _note_table("현금"))
    ln._R504_BLOCK_HEADING_OPENS_NOTHING = False
    try:
        assert list(_zones(tmp_path, body).values()) == [2]
    finally:
        ln._R504_BLOCK_HEADING_OPENS_NOTHING = True
