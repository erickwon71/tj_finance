"""R529 (2027-01-01): '주석1) 재무제표 작성기준' is a note heading (일신석재 20141113000370)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import legacy_notes as ln                                   # noqa: E402
from fin2.tests.test_r416c_implicit_note_zones import (                       # noqa: E402
    _body_ids, _note_table, _root, _stmt)
from parser.xml.section_detector import SEC_SEP_NOTE                          # noqa: E402

NOTES = ("<P>* 재무제표의 주석</P><P>주석1) 재무제표 작성기준</P><P>주석3) 위험관리</P>" + _note_table("현금")
         + "<P>1. 대손충당금 설정현황 1) 설정내역</P>" + _note_table("매출채권"))


def _zones(tmp_path, body):
    root = _root(tmp_path, body)
    return ln.legacy_note_tables_with_titles(root, _body_ids(root))


def test_zone_opens_and_titles_follow_the_word_number(tmp_path):
    got = _zones(tmp_path, _stmt("") + NOTES)
    assert list(got) == [SEC_SEP_NOTE]
    assert got[SEC_SEP_NOTE][0][1] == "3. 위험관리"
    assert len(got[SEC_SEP_NOTE]) == 1            # the bad debt table behind '1. 대손충당금 설정현황' is no note


def test_plainly_numbered_notes_keep_the_block_as_before(tmp_path):
    body = _stmt("") + "<P>1. 일반사항</P>" + _note_table("현금") + "<P>2. 대손충당금 설정현황</P>" + _note_table("매출채권")
    assert len(_zones(tmp_path, body)[SEC_SEP_NOTE]) == 2


def test_switch_off_reads_nothing_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(ln, "_R529_NOTE_WORD_NUMBER", False)
    assert _zones(tmp_path, _stmt("") + NOTES) == {}


@pytest.mark.parametrize("text", ["주석 16 참조) 일반사항", "주석 6. 재고자산을 참조하시기 바랍니다.", "주석4) 1,000", "(주석1) 일반사항", "1. 일반사항"])
def test_references_are_left_alone(text):
    assert ln._plain_heading(text) == text


def test_block_without_a_note_heading_still_opens_nothing(tmp_path):
    """R491 is unchanged: a reference to a note inside the block is no note heading."""
    assert _zones(tmp_path, _stmt("") + "<P>1. 대손충당금 설정현황</P><P>주석 6. 재고자산을 참조하시기 바랍니다.</P>"
                  + _note_table("매출채권")) == {}


def test_heading_glued_to_the_end_of_the_paragraph_before(tmp_path):
    body = _stmt("") + "<P>주석1) 재무제표 작성기준</P><P>영향은 중요하지 않습니다. 주석3) 위험관리</P>" + _note_table("현금")
    assert _zones(tmp_path, body)[SEC_SEP_NOTE][0][1] == "3. 위험관리"


@pytest.mark.parametrize("text", ["자세한 내용은 '주석3) 위험관리'", "자세한 내용은 주석3) 위험관리를 참조하십시오."])
def test_a_quoted_note_is_no_glued_heading(text):
    assert ln._zone_heading(text) == text
