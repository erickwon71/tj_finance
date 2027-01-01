"""R521: a '주석' tag inside a sentence or a split heading does not close the note zone (모아텍 20141128001632).
R522: a heading number split over two tags ('3' + '1. 현금흐름표') is read when it continues the numbering
(SH에너지화학 20141127000423)."""
from __future__ import annotations

import re

import pytest
from lxml import html

from fin2.extract import legacy_notes as ln
from fin2.tests.test_r416c_implicit_note_zones import _body_ids, _note_table, _root, _stmt
from fin2.verification import machine_note as mn
from parser.xml import section_detector as sd
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE

OPEN_C = "<P>3. 재무제표에 대한 주석(연결)</P>"
OPEN_S = "<P>4. 재무제표에 대한 주석(별도)</P>"
SENTENCE = "<P><SPAN>신용위험관리정책에 대한 설명은 </SPAN>\n<SPAN>주석</SPAN>\n<SPAN> 33에 기술하였습니다.</SPAN></P>"


def _read(root):
    return ln.legacy_note_tables_with_titles(root, _body_ids(root))


def _sentence_doc():
    return (_stmt("연결 ") + _stmt("") + OPEN_C + "<P>12. 매입채무</P>" + _note_table("매입채무") + SENTENCE
            + "<P>13. 단기차입금</P>" + _note_table("차입금") + OPEN_S + "<P>1. 일반사항</P>" + _note_table("현금"))


def test_note_word_in_a_sentence_keeps_the_zone_open(tmp_path):
    got = _read(_root(tmp_path, _sentence_doc()))
    assert [t for _, t in got[SEC_CONSOL_NOTE]] == ["12. 매입채무", "13. 단기차입금"]
    assert [t for _, t in got[SEC_SEP_NOTE]] == ["1. 일반사항"]


def test_r521_switch_off_closes_the_zone(tmp_path, monkeypatch):
    monkeypatch.setattr(ln, "_R521_NOTE_WORD_FRAGMENT", False)
    assert [t for _, t in _read(_root(tmp_path, _sentence_doc()))[SEC_CONSOL_NOTE]] == ["12. 매입채무"]


def test_split_zone_heading_opens_and_stays_open(tmp_path):
    body = (_stmt("연결 ") + _stmt("") + "<P><SPAN>2. 연결재무제표 </SPAN>\n<SPAN>주석</SPAN></P>"
            + "<P>1. 일반사항</P>" + _note_table("현금"))
    assert len(_read(_root(tmp_path, body)).get(SEC_CONSOL_NOTE, [])) == 1


def test_a_bare_heading_line_still_closes(tmp_path):
    """R6: '주석' alone on its line names no basis; that reading is unchanged, with or without a SPAN."""
    for line in ("<P>주석</P>", "<P><SPAN>주석</SPAN></P>", "<P><SPAN>주석</SPAN>&amp;cr;</P>"):
        body = _stmt("연결 ") + _stmt("") + OPEN_C + _note_table("현금") + line + _note_table("차입금")
        assert len(_read(_root(tmp_path, body))[SEC_CONSOL_NOTE]) == 1


def test_the_machine_reads_the_same_zone():
    doc = ("<document><section-1><title>XI. 재무제표 등</title>" + OPEN_C + _note_table("매입채무") + SENTENCE
           + _note_table("차입금") + "</section-1></document>")
    doc = re.sub(r"</?[A-Z]+", lambda m: m.group(0).lower(), doc)        # the machine reads a lower-case HTML tree
    assert [b for b, _ in mn._legacy_zone_tables(html.fromstring(doc))] == ["consolidated"] * 2


@pytest.mark.parametrize("text, no, want", [
    ("3 1. 현금흐름표", 30, (31, "현금흐름표")), ("3 6 . 우발부채와 약정사항", 35, (36, "우발부채와 약정사항")),
    ("1 6. 담보제공자산 등", 14, (16, "담보제공자산 등")),
    ("3 1. 현금흐름표", 5, None),                      # would jump over notes 6..30
    ("1 2. 재고자산", 12, None), ("1 2. 재고자산", 20, None), ("3 1.5 배", 30, None),
    ("31. 현금흐름표", 30, (31, "현금흐름표")), ("7. 기타자산", 30, (7, "기타자산")),
])
def test_split_heading_number(text, no, want):
    assert sd.next_note_heading(text, no) == want


def test_r522_switch_off(monkeypatch):
    monkeypatch.setattr(sd, "_R522_SPLIT_HEADING_NUMBER", False)
    assert sd.next_note_heading("3 1. 현금흐름표", 30) is None


def test_section_pass_files_the_table_under_the_split_heading(tmp_path):
    p = ("<P><SPAN>3</SPAN>\n<SPAN>1.</SPAN>\n<SPAN> 현금흐름표</SPAN></P>", "<TITLE>3 1. 현금흐름표</TITLE>")
    from parser.xml.dart_xml_parser import _parse_xml_file
    for head in p:
        f = tmp_path / "s.xml"
        f.write_text("<?xml version=\"1.0\" encoding=\"utf-8\"?><DOCUMENT><BODY><SECTION-2><TITLE>5. 재무제표 주석</TITLE>\n"
                     "<P>29. 금융상품</P><P>30. 특수관계자 거래</P>" + _note_table("매출") + head + _note_table("감가상각비")
                     + "</SECTION-2></BODY></DOCUMENT>", encoding="utf-8")
        got = sd.assign_note_tables_with_titles(_parse_xml_file(f))[SEC_SEP_NOTE]
        assert [t for _, t in got] == ["30. 특수관계자 거래", "31. 현금흐름표"]
