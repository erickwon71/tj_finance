"""R515: a note zone marker printed in one paragraph with the first note opens the zone (서울바이오시스 20140515000140).
R516: a document that only refers to an attached report for its notes has no notes, so a zero-row reading may replace the
loaded rows (세원정공 20140303000364)."""
from __future__ import annotations

import pytest
from lxml import html

import fin2.extract.layer3_corrections as l3
from fin2.extract import legacy_notes as ln
from fin2.extract.report_lines import store_note_lines
from fin2.tests.test_r416c_implicit_note_zones import _body_ids, _note_table, _root, _stmt
from fin2.tests.test_r435_attachment_note_storage import RCEPT, _q, _row, session  # noqa: F401
from fin2.tests.test_r489_reload_attachment_notes import filing  # noqa: F401
from fin2.verification import machine_note as mn
from fin2.verification import ops
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE

REF_C = "<P>※ 연결재무제표에 대한 주석은 첨부된 연결재무제표에 대한 검토보고서를 참조하시기 바랍니다.</P>"
REF_S = "<P>※ 재무제표에 대한 주석본 보고서의 첨부서류 중 반기검토보고서의 주석사항과 내용이 동일하여 기재를 생략합니다.</P>"
LONG = "주식회사 세원정공(이하 '당사')은 자동차부품의 제조판매를 주사업목적으로 설립되었습니다."
BOTH = _stmt("연결 ") + _stmt("")          # both kinds printed first: the marker-less path opens nothing


def _count(root):
    return {k: len(v) for k, v in ln.legacy_note_tables_with_titles(root, _body_ids(root)).items()}


@pytest.mark.parametrize("head", ["4. 재무제표에 대한 주석4.1. 일반사항", "2) 별도재무제표에 대한 주석1. 당사의 개요",
                                  "4. 개별재무제표에 대한 주석가. 영업부문 정보", "마. 재무제표에 대한 주석========== 1. 회사의 개요(1)"])
def test_marker_glued_to_the_first_note_opens_the_zone(tmp_path, head):
    assert _count(_root(tmp_path, BOTH + f"<P>{head} {LONG}</P>" + _note_table("현금"))) == {SEC_SEP_NOTE: 1}


def test_switch_off_restores_the_empty_result(tmp_path, monkeypatch):
    monkeypatch.setattr(ln, "_R515_GLUED_MARKER", False)
    assert _count(_root(tmp_path, BOTH + f"<P>4. 재무제표에 대한 주석4.1. 일반사항 {LONG}</P>" + _note_table("현금"))) == {}


def test_reference_sentence_ends_the_zone_of_a_glued_document(tmp_path):
    body = BOTH + f"<P>1) 연결재무제표에 대한 주석1. 지배기업의 개요 {LONG}</P>" + _note_table("현금") + REF_S + _note_table("매출채권")
    assert _count(_root(tmp_path, body)) == {SEC_CONSOL_NOTE: 1}


def test_reference_sentences_alone_open_nothing(tmp_path):
    root = _root(tmp_path, BOTH + REF_C + REF_S + _note_table("매출채권"))
    assert _count(root) == {} and ln.notes_only_referred(root)


def test_misprinted_basis_marker_splits_the_notes(tmp_path):
    body = BOTH + "<P>1) 연결 제무제표 주석</P>" + _note_table("현금") + "<P>2) 별도 제무제표 주석</P>" + _note_table("현금")
    assert _count(_root(tmp_path, body)) == {SEC_CONSOL_NOTE: 1, SEC_SEP_NOTE: 1}


def test_misprinted_heading_above_a_reference_line_opens_nothing(tmp_path):
    body = BOTH + "<P>2. 연결제무제표에 대한 주석사항</P>" + REF_C + _note_table("매출채권")
    root = _root(tmp_path, body)
    assert _count(root) == {} and ln.notes_only_referred(root)


@pytest.mark.parametrize("extra", ["<P>7. 범주별 금융상품</P>", "<P>재무제표에 대한 주석</P>",
                                   f"<P>2) 별도재무제표에 대한 주석1. 당사의 개요 {LONG}</P>"])
def test_any_note_of_its_own_is_not_only_referred(tmp_path, extra):
    assert not ln.notes_only_referred(_root(tmp_path, BOTH + REF_C + extra + _note_table("현금")))


def test_no_reference_sentence_is_not_only_referred(tmp_path):
    assert not ln.notes_only_referred(_root(tmp_path, BOTH + _note_table("현금")))


@pytest.fixture
def referred_filing(filing, monkeypatch):  # noqa: F811
    """Loaded body rows, a zero-row extraction, and no attachment rows that an older exception could rely on."""
    store_note_lines(filing.session, RCEPT, [_row("separate", 0)])
    filing.session.commit()
    monkeypatch.setattr(l3, "extract_xml_with_corrections", lambda *_a, **_k: ([], []))
    monkeypatch.setattr(ops, "_body_notes_are_attached", lambda *_a: False)
    return filing


@pytest.mark.parametrize("referred, status", [(True, "done"), (False, "failed")])
def test_reload_drops_body_rows_only_when_the_notes_are_elsewhere(referred_filing, monkeypatch, referred, status):
    monkeypatch.setattr(ops, "_notes_only_referred", lambda _p: referred)
    assert ops._reload_note(RCEPT, "t")[0] == status
    assert (("separate", 0, None) in _q(referred_filing.session)) is not referred


def test_ops_reads_the_document_and_honours_the_switch(tmp_path, monkeypatch):
    _root(tmp_path, BOTH + REF_C + REF_S + _note_table("매출채권"))
    assert ops._notes_only_referred(str(tmp_path / "d.xml")) is True
    monkeypatch.setattr(ops, "_R516_DROP_ROWS_OF_REFERRED_NOTES", False)
    assert ops._notes_only_referred(str(tmp_path / "d.xml")) is False


def test_machine_opens_no_zone_at_a_reference_sentence(monkeypatch):
    doc = "<body><section-1><title>XI. 재무제표 등</title>" + REF_S + _note_table("매출채권") + "</section-1></body>"
    assert mn._legacy_zone_tables(html.fromstring(doc)) == []
    monkeypatch.setattr(mn, "_MN125_REFERENCE_CLOSES_ZONE", False)          # R523 covers the same sentence; each switch alone
    assert mn._legacy_zone_tables(html.fromstring(doc)) == []
    monkeypatch.setattr(mn, "_MN122_REFERENCE_OPENS_NOTHING", False)
    assert len(mn._legacy_zone_tables(html.fromstring(doc))) == 1
