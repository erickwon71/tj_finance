"""R523: a printed line that only sends the reader to the attached report opens no note zone (아시아종묘 20141229000301,
비에이치아이 20140828000624). R523-b: the report form's debt securities tables are no note tables."""
from __future__ import annotations

import pytest
from lxml import html

import fin2.extract.layer3_corrections as l3
from fin2.extract import legacy_notes as ln
from fin2.extract.report_lines import store_note_lines
from fin2.tests.test_r416c_implicit_note_zones import _body_ids, _note_table, _root, _stmt
from fin2.tests.test_r435_attachment_note_storage import RCEPT, _row, session  # noqa: F401
from fin2.tests.test_r489_reload_attachment_notes import filing  # noqa: F401
from fin2.verification import machine_note as mn
from fin2.verification import ops
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE

BOTH = _stmt("연결 ") + _stmt("")
CELL = "<TABLE><TBODY><TR><TD>별첨 연결재무제표에 대한 주석 참조</TD></TR></TBODY></TABLE>"
SPAN_REF = ("<P><SPAN>2. 재무제표에 대한 주석</SPAN>- 연결재무제표 및 재무제표에 대한 주석은 첨부된 검토보고서의 주석을 "
            "참고하시기 바랍니다.</P>")
NEXT_LINE_REF = "<P>2. 재무제표에 대한 주석</P><P>첨부된 분기검토보고서를 참조하시기 바랍니다.</P>"
MARKER = "<P>2. 재무제표에 대한 주석</P>"
DEBT = ("<TABLE><TBODY><TR><TD>발행회사</TD><TD>증권종류</TD><TD>발행방법</TD><TD>발행일자</TD><TD>권면총액</TD></TR>"
        "<TR><TD>비에이치아이(주)</TD><TD>회사채</TD><TD>사모</TD><TD>2014.01.02</TD><TD>10,000</TD></TR></TBODY></TABLE>")
UNPAID = ("<TABLE><TBODY><TR><TD>잔여만기</TD><TD>1년 이하</TD><TD>1년초과2년이하</TD><TD>합 계</TD></TR>"
          "<TR><TD>미상환 잔액</TD><TD>1,000</TD><TD>2,000</TD><TD>3,000</TD></TR></TBODY></TABLE>")


def _count(root):
    return {k: len(v) for k, v in ln.legacy_note_tables_with_titles(root, _body_ids(root)).items()}


def _machine(body):
    return len(mn._legacy_zone_tables(html.fromstring("<body><section-1><title>XI. 재무제표 등</title>" + body + "</section-1></body>")))


@pytest.mark.parametrize("ref", [CELL, SPAN_REF, NEXT_LINE_REF])
def test_a_reference_opens_no_zone(tmp_path, monkeypatch, ref):
    body = BOTH + ref + _note_table("매출채권")
    assert _count(_root(tmp_path, body)) == {} and _machine(ref + _note_table("매출채권")) == 0
    monkeypatch.setattr(ln, "_R523_REFERENCE_IS_NO_MARKER", False)
    assert sum(_count(_root(tmp_path, body)).values()) == 1
    monkeypatch.setattr(mn, "_MN125_REFERENCE_CLOSES_ZONE", False)
    assert _machine(ref + _note_table("매출채권")) == 1


def test_a_reference_closes_the_open_zone_and_a_later_marker_opens_its_own(tmp_path):
    body = (BOTH + "<P>1. 연결재무제표에 대한 주석</P>" + _note_table("현금") + SPAN_REF + _note_table("매출채권")
            + MARKER + _note_table("현금") + _note_table("차입금"))
    assert _count(_root(tmp_path, body)) == {SEC_CONSOL_NOTE: 1, SEC_SEP_NOTE: 2}


def test_notes_printed_behind_a_reference_are_kept(tmp_path):
    body = BOTH + "<P>1. 연결재무제표에 대한 주석</P>" + _note_table("현금") + SPAN_REF + "<P>1. 회사의 개요</P>" + _note_table("현금")
    assert _count(_root(tmp_path, body)) == {SEC_CONSOL_NOTE: 1, SEC_SEP_NOTE: 1}


def test_a_sentence_quoting_one_note_does_not_close_the_zone(tmp_path):
    body = BOTH + MARKER + _note_table("현금") + "<P>세부사항은 재무제표에 대한 주석 17을 참조하시기 바랍니다.</P>" + _note_table("차입금")
    assert _count(_root(tmp_path, body)) == {SEC_SEP_NOTE: 2}


@pytest.mark.parametrize("line", [
    "<P>2. 연결재무제표에 대한 주석 'III. 재무에 관한 사항 -1.연결재무제표 이용상의 유의점 참조</P><P>1. 부문정보</P>",
    "<P>연결재무제표에 대한 주석 - 계속 34. 현금흐름표(1) 현금흐름표상의 현금과 현금및현금성자산은 동일합니다.</P>",
    "<P>(주1) 연결재무제표에 대한 주석16.충당부채 참조</P>"])
def test_a_line_pointing_inside_the_report_does_not_close_the_zone(tmp_path, line):
    body = BOTH + "<P>1. 연결재무제표에 대한 주석</P>" + _note_table("현금") + line + _note_table("차입금")
    assert _count(_root(tmp_path, body)) == {SEC_CONSOL_NOTE: 2}


def test_a_note_subject_behind_the_reference_reopens_the_zone(tmp_path):
    """20140813000396: '... 주석사항을 참조 하시기 바랍니다.' and then '- . 유형자산', printed in the body."""
    body = BOTH + SPAN_REF + "<P>- . 유형자산 당반기와 전반기 중 유형자산의 주요 변동은 다음과 같습니다.</P>" + _note_table("토지")
    assert _count(_root(tmp_path, body)) == {SEC_SEP_NOTE: 1}


def test_only_referred_document_opens_nothing_at_a_plain_numbered_heading(tmp_path):
    ref = "<P>※ 재무제표에 대한 주석은 첨부의 제33기 반기 재무제표에 대한 검토보고서에 기재되어 있습니다.</P>"
    body = _stmt("") + ref + "<P>3. 대 손충당금 설정 현황</P>" + _note_table("매출채권")
    assert _count(_root(tmp_path, body)) == {}


def test_debt_form_tables_are_left_out_of_real_notes(tmp_path, monkeypatch):
    body = MARKER + _note_table("현금") + "<P>5. 채무증권 발행실적 등</P>" + DEBT + UNPAID
    assert _count(_root(tmp_path, BOTH + body)) == {SEC_SEP_NOTE: 1} and _machine(body) == 1
    monkeypatch.setattr(ln, "_R523B_DEBT_FORM_TABLES", False)
    assert _count(_root(tmp_path, BOTH + body)) == {SEC_SEP_NOTE: 3}


@pytest.mark.parametrize("rows_when_off, status", [(True, "done"), (False, "failed")])
def test_reload_accepts_zero_rows_only_when_the_rule_made_them(filing, monkeypatch, rows_when_off, status):  # noqa: F811
    store_note_lines(filing.session, RCEPT, [_row("separate", 0)])
    filing.session.commit()
    for name in ("_body_notes_are_attached", "_notes_only_referred"):
        monkeypatch.setattr(ops, name, lambda *_a: False)
    monkeypatch.setattr(l3, "extract_xml_with_corrections", lambda *_a, **_k: (
        [_row("separate", 0)] if rows_when_off and not ln._R523_REFERENCE_IS_NO_MARKER else [], []))
    assert ops._reload_note(RCEPT, "t")[0] == status
    assert ln._R523_REFERENCE_IS_NO_MARKER and ln._R523B_DEBT_FORM_TABLES and ln._R491_OTHER_MATTERS_BLOCK
