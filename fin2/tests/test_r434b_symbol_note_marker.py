"""R434-b (2026-12-19): a note zone marker printed with a bullet symbol / enumerator and no '에 대한' ('▣연결재무제표 주석'
에이스테크 20140530000327, '가. 연결재무제표의 대한 주석', 'Ⅰ. 연결재무제표에 관한 주석') opens the zone with its own kind."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest                                                                  # noqa: E402

from fin2.extract import legacy_notes as ln                                   # noqa: E402
from fin2.tests.test_r416c_implicit_note_zones import _body_ids, _note_table, _root, _stmt   # noqa: E402
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE         # noqa: E402


@pytest.mark.parametrize("text,kind", [
    ("▣연결재무제표 주석", SEC_CONSOL_NOTE), ("▣별도재무제표 주석", SEC_SEP_NOTE),
    ("가. 연결재무제표의 대한 주석", SEC_CONSOL_NOTE), ("나. 개별재무제표의 대한 주석", SEC_SEP_NOTE),
    ("Ⅰ. 연결재무제표에 관한 주석", SEC_CONSOL_NOTE), ("1. 당반기 연결재무제표 주석", SEC_CONSOL_NOTE),
    ("2. 별도재무제표 등의 대한 주석", SEC_SEP_NOTE), ("○ 별도재무제표의 주석", SEC_SEP_NOTE),
])
def test_marker_forms(text, kind):
    assert ln._is_note_marker(text) and ln._marker_kind(text) == kind


@pytest.mark.parametrize("text", ["5. 연결재무제표 및 별도재무제표의 주석", "퇴직연금급여 - 확정급여제도(주석", "연결재무제표 주석 참조"])
def test_sentences_and_two_basis_lines_are_no_marker(text):
    assert not ln._is_note_marker(text)


def test_bare_note_word_opens_nothing():
    assert ln._marker_kind("주석") is None


def test_zones_split_by_symbol_markers(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + _stmt("") + "<P>▣연결재무제표 주석</P><P>1. 일반 사항</P>" + _note_table("연결")
                 + "<P>▣별도재무제표 주석</P><P>1. 중요한 회계정책</P>" + _note_table("별도"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert len(got.get(SEC_CONSOL_NOTE, [])) == 1 and len(got.get(SEC_SEP_NOTE, [])) == 1


def test_partial_markers_keep_zone_of_old_reading(tmp_path):
    """20140515001107: only the separate notes carry a marker; the consolidated zone found by R416-c is kept."""
    root = _root(tmp_path, _stmt("연결 ") + "<P>1. 일반사항 연결회사는</P>" + _note_table("연결") + _stmt("")
                 + "<P>2) 별도 재무제표 주석</P><P>1. 일반사항</P>" + _note_table("별도"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert len(got.get(SEC_CONSOL_NOTE, [])) == 1 and len(got.get(SEC_SEP_NOTE, [])) == 1
