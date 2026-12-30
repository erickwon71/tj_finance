"""R491 (2026-12-30): the report's "other matters" block printed after the statements of an old-layout document is no
note zone (비츠로테크 20131114001233, SGA솔루션즈 20140214000197, 인터엠 20140214000363)."""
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
    "2. 기타 회계정보에 관한 사항",
    "2. 대손충당금 설정현황 해당사항 없습니다.",
    "1. 대손충당금 ① 대손충당금 설정내역 (단위:원)",
    "3. 기타 1. 채무증권 발행실적",
])
def test_other_matters_block_opens_no_zone(tmp_path, heading):
    body = _stmt("") + f"<P>{heading}</P>" + _note_table("매출채권") + "<P>3. 재고자산 현황</P>" + _note_table("상품")
    assert _zones(tmp_path, body) == {}


@pytest.mark.parametrize("note_heading", ["1. 일반사항", "7. 범주별금융상품", "6. 무형자산"])
def test_document_with_a_note_heading_is_read_as_before(tmp_path, note_heading):
    """001567 / 141114001056: the notes follow the block, so nothing changes."""
    body = (_stmt("") + "<P>2. 대손충당금 설정현황</P>" + _note_table("매출채권")
            + f"<P>{note_heading}</P>" + _note_table("현금"))
    assert list(_zones(tmp_path, body).values()) == [2]


def test_without_the_block_the_generic_opener_is_unchanged(tmp_path):
    body = _stmt("") + "<P>3. 재고자산</P>" + _note_table("상품")
    assert list(_zones(tmp_path, body).values()) == [1]


def test_switch_off_restores_the_old_result(tmp_path):
    body = _stmt("") + "<P>2. 기타 회계정보에 관한 사항</P>" + _note_table("매출채권")
    ln._R491_OTHER_MATTERS_BLOCK = False
    try:
        assert list(_zones(tmp_path, body).values()) == [1]
    finally:
        ln._R491_OTHER_MATTERS_BLOCK = True
