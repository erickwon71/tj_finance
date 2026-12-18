"""R416-c (2026-12-18): a legacy (2014) document with no printed note marker line opens a note zone at the numbered
heading that opens the notes after statement tables ('2. 유의적인 회계정책', '1. 일반사항'); the zone kind is the kind of the
statements printed since the previous zone; mixed kinds before the first zone (대양금속 20140530000315) open nothing."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import legacy_notes as ln                                   # noqa: E402
from parser.xml.dart_xml_parser import _parse_xml_file                        # noqa: E402
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE         # noqa: E402


def _tbl(text_cells):
    rows = "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in text_cells)
    return f"<TABLE>{rows}</TABLE>\n"


def _stmt(kind_word):
    return _tbl([[f"{kind_word}재무상태표 제 30 기 3분기말 2014.09.30 현재"]]) + _tbl([["자산", "1,000", "2,000"]])


def _note_table(tag):
    return _tbl([["구분", "금액"], [f"{tag}", "1,234,567"], ["합계", "2,345,678"]])


def _root(tmp_path, body):
    xml = ("<?xml version=\"1.0\" encoding=\"utf-8\"?><DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>\n"
           f"{body}</SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "d.xml"
    p.write_text(xml, encoding="utf-8")
    return _parse_xml_file(p)


def _body_ids(root):
    return {id(t) for t in root.iter("TABLE") if "재무상태표 제" in "".join(t.itertext()) or "자산1,000" in "".join(t.itertext()).replace(" ", "")}


def test_zone_opens_at_note_opening_heading_after_consolidated_statements(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + "<P>2. 유의적인 회계정책</P>" + _note_table("현금") +
                 _stmt("") + "<P>가.(별도)재무제표의 대한 주석1. 회사의 개요 당사는 설립되어</P>" + _note_table("차입금"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert len(got.get(SEC_CONSOL_NOTE, [])) == 1 and len(got.get(SEC_SEP_NOTE, [])) == 1


def test_mixed_statement_kinds_before_the_notes_open_nothing(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + _stmt("") + "<P>1. 일반사항</P>" + _note_table("현금"))
    assert ln.legacy_note_tables_with_titles(root, _body_ids(root)) == {}


def test_document_with_a_printed_marker_keeps_the_marker_path(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + "<P>연결재무제표에 대한 주석</P><P>1. 일반사항</P>" + _note_table("현금"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert list(got) == [SEC_CONSOL_NOTE] and len(got[SEC_CONSOL_NOTE]) == 1


def test_bare_word_juseok_is_no_marker(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + "<P><SPAN>주석</SPAN></P><P>2. 유의적인 회계정책</P>" + _note_table("현금"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert len(got.get(SEC_CONSOL_NOTE, [])) == 1


def test_switch_off_restores_the_old_result(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + "<P>2. 유의적인 회계정책</P>" + _note_table("현금"))
    ln._R416C_IMPLICIT_ZONES = False
    try:
        assert ln.legacy_note_tables_with_titles(root, _body_ids(root)) == {}
    finally:
        ln._R416C_IMPLICIT_ZONES = True


def test_generic_opener_any_small_numbered_note_heading_after_statements(tmp_path):
    """R416-c2: '5. 현금및현금성자산' / '1. 금융상품의 범주 및 공정가치' right after the statements opens the zone too."""
    root = _root(tmp_path, _stmt("연결 ") + "<P>5. 현금및현금성자산 당분기말 현재 내역은 다음과 같습니다.</P>" + _note_table("현금"))
    got = ln.legacy_note_tables_with_titles(root, _body_ids(root))
    assert len(got.get(SEC_CONSOL_NOTE, [])) == 1


def test_generic_opener_ignores_large_numbers_and_switch_off(tmp_path):
    root = _root(tmp_path, _stmt("연결 ") + "<P>45. 현금및현금성자산 내역</P>" + _note_table("현금"))
    assert ln.legacy_note_tables_with_titles(root, _body_ids(root)) == {}
    root = _root(tmp_path, _stmt("연결 ") + "<P>5. 현금및현금성자산 내역</P>" + _note_table("현금"))
    ln._R416C_GENERIC_OPENER = False
    try:
        assert ln.legacy_note_tables_with_titles(root, _body_ids(root)) == {}
    finally:
        ln._R416C_GENERIC_OPENER = True
