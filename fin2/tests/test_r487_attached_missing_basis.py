"""R487: a manifest that saved the consolidated notes does not close the separate ones, and a sentence that sends both the
consolidated and the separate notes to the attached reports is not a consolidated-only reference (삼성전기 20140814000756)."""
from __future__ import annotations

import json
from datetime import date

import pytest

from collector import attached_report as ar
from fin2.extract import attached_note_ref as an
from fin2.tests.test_r435_attached_report_collector import _PAGE, _Fake, _toc

RCEPT = "20140829000403"
TODAY = date(2026, 12, 30)


@pytest.mark.parametrize("text, hint", [
    ("※ 주석 : 상기 연결재무제표 및 재무제표에 대한 주석은 첨부된 연결검토보고서 및 별도검토보고서의 주석사항과 동일하므로 이를 참조하시기 바랍니다.", "both"),
    ("연결 및 별도 재무제표에 대한 주석사항은 첨부 '검토보고서\"를 참고 바랍니다.", "both"),
    ("첨부된 연결검토보고서 및 검토보고서의 재무제표의 주석사항을 참조바랍니다.", "both"),
    ("상기 재무제표에 대한 주석 내용은 감사인의 감사보고서상의 재무제표에 대한 주석 사항과 그 내용이 동일하므로 첨부된 '감사보고서'와 "
     "'연결감사보고서'의 재무제표에 대한 주석을 참조하시기 바랍니다.", "both"),
    ("※ 분기 별도재무제표에 대한 주석은 별첨하는 별도검토보고서상의 주석사항과 동 일합니다.", None),
    ("※ 당반기말 현재 재무제표에 대한 주석사항은 별도 첨부된 '제65기 반기 검토보고서'를 참조하시기 바라며, 참고로 상기 연결재무제표 등 "
     "계정과목은 첨부된 연결검토보고서 계정과목을 참고로 하여 공시용 프로그램상 가장 근접한 계정과목을 사용하였습니다.", None),
    # still consolidated only
    ("상기 재무제표에 대한 주석 내용은 감사인의 검토보고서상의 연결재무제표에 대한 주석 사항과 그 내용이 동일하므로 첨부된 "
     "'연결검토보고서'의 주석을 참조하시기 바랍니다.", "consolidated"),
    ("연결재무제표에 대한 주석 재무제표에 대한 주석은 첨부서류인 \"연결반기검토보고서\"의 \"반기재무제표에 대한 주석\"을 참조하시기 바랍니다.", "consolidated"),
    ("※ 연결재무제표에 대한 주석은 별첨된 연결검토보고서상의 주석을 참고하시길 바랍니다. ※ 별도재무제표는 아래와 같습니다.", "consolidated"),
])
def test_basis_hint(text, hint):
    ref = an.classify_sentence(text)
    assert ref is not None and ref.basis_hint == hint


def test_both_asks_for_each_basis_the_body_lacks():
    both = an.AttachedNoteRef("x", "review", "both")
    assert an.bases_to_fetch([both], {}) == {"consolidated", "separate"}
    assert an.bases_to_fetch([both], {"separate": 9}) == {"consolidated"}
    assert an.bases_to_fetch([both], {"separate": 9, "consolidated": 9}) == set()


def test_hint_switch_off(monkeypatch):
    monkeypatch.setattr(an, "_R487_BOTH_BASES", False)
    assert an.classify_sentence("연결재무제표 및 재무제표에 대한 주석은 첨부된 검토보고서를 참조").basis_hint == "consolidated"


@pytest.mark.parametrize("node, hint", [
    ("&cr;다. 연결 재무제표 및 재무재표에 대한 주석은 첨부된 검토보고서 참조.&cr;", "both"),                       # 20140530000639
    ("2014년 3분기연결재무제표등 과 3분기재무제표등의 주석사항은 외부감사인의 감사보고서의 ' 3분기연결재무제표에 대한 주석사항' 및 "
     "'3분기재무제표에 대한 주석사항'과 동일하므로 첨부된 검토보고서를 참조하시기 바랍니다.&cr;", "both"),          # 20141201000467
    ("재무제표에 대한 주석은 첨부한 제60기 분기검토보고서의 주석사항을 참조하시기 바랍니다.&cr;&cr;5. 대손충당금 설정현황&cr;"
     "5-1. 최근3사업연도 계정과목별 대손충당금 설정내역", None),                                                # 20140530001480
    ("가.(별도)재무제표의 대한 주석&cr;- 첨부의 [검토보고서]상의 주석을 참조하시길 바랍니다.&cr;&cr;", None),       # 20140829000572
    ("- 동 보고서와 함께 첨부된 반기검토보고서(별도)상의 주석 내용과 동일하오니&cr;참조 바랍니다.&cr;", None),       # 20150817000889
])
def test_r487b_printed_variants(node, hint, monkeypatch):
    refs = an.find_attached_note_refs([node])
    assert [r.basis_hint for r in refs] == [hint]
    monkeypatch.setattr(an, "_R487B_PRINTED_VARIANTS", False)
    assert [r.basis_hint for r in an.find_attached_note_refs([node])] in ([], ["consolidated"])


@pytest.mark.parametrize("node", [
    "3. 소송 현황&cr;첨부된 검토보고서의 주석을 참조하시기 바랍니다.",                       # the line's topic is the heading above it
    "재무제표에 대한 주석은 재무제표에 대한 검토보고서를 참조하시기 바랍니다.&cr;5. 기타",      # no 첨부 (R6)
    "재무제표에 대한 주석은 첨부된 감사보고서 주석 12를 참조하시기 바랍니다.&cr;5. 기타",       # one note
])
def test_r487b_narrower_lines_are_no_trigger(node):
    assert an.find_attached_note_refs([node]) == []


def test_missing_basis_is_fetched_once_and_the_saved_file_is_left_alone(tmp_path):
    ar.fetch_attachment_notes(_Fake(), RCEPT, tmp_path, {"consolidated"})
    mf, saved = tmp_path / f"{RCEPT}.att.json", tmp_path / f"{RCEPT}.att2.xml"
    saved.write_text("untouched", encoding="utf-8")
    both = {"consolidated", "separate"}
    assert not ar._needs_fetch(mf, RCEPT, TODAY, {"consolidated"})
    assert ar._needs_fetch(mf, RCEPT, TODAY, both)
    f = _Fake()
    m = ar.fetch_attachment_notes(f, RCEPT, tmp_path, both)
    assert {a["idx"]: (a["basis"], a["status"]) for a in m["attachments"]} == {
        1: ("separate", "saved"), 2: ("consolidated", "saved")}
    assert ("sec", "4316034") not in f.calls and saved.read_text(encoding="utf-8") == "untouched"
    assert (tmp_path / f"{RCEPT}.att1.xml").exists()
    assert not ar._needs_fetch(mf, RCEPT, TODAY, both)                  # final now


def test_a_tried_attachment_without_notes_is_not_tried_again(tmp_path):
    p = tmp_path / "x.att.json"
    p.write_text(json.dumps({"attachments": [{"status": "saved", "basis": "consolidated"},
                                             {"status": "no_note_node", "basis": "separate"}]}), encoding="utf-8")
    assert not ar._needs_fetch(p, RCEPT, TODAY, {"consolidated", "separate"})


def test_numbers_stay_when_dart_lists_another_attachment(tmp_path):
    ar.fetch_attachment_notes(_Fake(), RCEPT, tmp_path, {"consolidated"})
    f = _Fake()
    page = _PAGE.replace('<option value="rcpNo=20140829000403&amp;dcmNo=4316040" >2014.08.29&nbsp;정관</option>',
                         '<option value="rcpNo=20140829000403&amp;dcmNo=4316000" >2014.08.29&nbsp;검토보고서</option>')
    f.fetch_toc_page = lambda rcept_no, dcm_no=None: page if dcm_no is None else _toc(dcm_no)
    m = ar.fetch_attachment_notes(f, RCEPT, tmp_path, {"consolidated", "separate"})
    assert {a["dcm_no"]: a["idx"] for a in m["attachments"]} == {"4316033": 1, "4316034": 2, "4316000": 3}


def test_fetch_switch_off(tmp_path, monkeypatch):
    ar.fetch_attachment_notes(_Fake(), RCEPT, tmp_path, {"consolidated"})
    monkeypatch.setattr(ar, "_R487_FETCH_MISSING_BASIS", False)
    assert not ar._needs_fetch(tmp_path / f"{RCEPT}.att.json", RCEPT, TODAY, {"separate"})
