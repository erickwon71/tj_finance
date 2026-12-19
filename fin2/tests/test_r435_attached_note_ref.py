"""R435 (2026-12-19): a filing that says its whole notes are in an attached audit/review report triggers the attachment
fetch; a reference to one note or to a narrower topic does not (docs/plans/attached_report_notes_2026-12-19.md, step 2)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest                                                                  # noqa: E402

from fin2.extract import attached_note_ref as an                              # noqa: E402


@pytest.mark.parametrize("text,basis", [
    ("본 연결재무제표에 대한 주석은 첨부된 연결감사보고서의 재무제표에 대한 주석과 동일하오니 첨부된 감사보고서를 참조하시기 바랍니다", "consolidated"),
    ("상기 재무제표에 대한 주석은 첨부된 외부감사인의 검토보고서를 참조하시기 바랍니다.", None),
    ("첨부된 연결검토보고서 주석내용을 참조바랍니다", "consolidated"),
    ("2. 연결재무제표의 주석 연결재무제표의 주석은 첨부 연결검토보고서의 주석을 참조하시기 바랍니다.", "consolidated"),
    ("※ 연결재무제표에 대한 상세한 주석 사항은 공시 첨부서류인 \"3분기연결검토보고서의 주석\"을 참조하시기 바랍니다.", "consolidated"),
    ("당반기의 재무제표에 대한 주석은 반기연결검토보고서상의 반기재무제표에 대한 주석과 동일합니다. 첨부된 반기연결검토보고서의 주석을 참고 바랍니다.", "consolidated"),
])
def test_whole_notes_reference_triggers(text, basis):
    r = an.classify_sentence(text)
    assert r is not None and r.basis_hint == basis


@pytest.mark.parametrize("text", [
    "* 중요한 소송사건은 첨부된 검토보고서의 주석을 참조하시기 바랍니다.",
    "※ 상세한 내용은 첨부된 연결검토보고서의 주석 중 '12. 금융상품'을 참조하시기 바랍니다.",
    "※ 아래에 기재된 내용은 당사의 재무제표 작성기준 및 중요한 회계정책 중 중요사항만을 간략히 요약한 것입니다. 자세한 사항은 첨부된 검토보고서의 주석을 참조하시기 바랍니다.",
    "본 사업보고서의 재무정보 이용상의 유의점은 첨부문서 중 감사보고서상의 주석사항과 동일하오니 참고해주시기 바랍니다.",
    "시장위험 관리의 내용은 첨부된 감사보고서의 주석을 참조하시기 바랍니다.",
    "그외 담보제공 및 채무보증 등의 내역은 첨부된 감사/검토보고서 주석의 우발부채 및 약정사항을 참조하시기 바랍니다.",
    "이 감사보고서는 감사보고서일 현재로 유효한 것입니다. 첨부된 회사의 재무제표에 중요한 영향을 미칠 수 있습니다.",
    "첨부 : 1. 독립된 감사인의 내부회계관리제도 검토보고서",
])
def test_partial_or_unrelated_does_not_trigger(text):
    assert an.classify_sentence(text) is None


def test_switch_off():
    an._R435_ATTACHED_NOTE_REF = False
    try:
        assert an.classify_sentence("상기 재무제표에 대한 주석은 첨부된 외부감사인의 검토보고서를 참조하시기 바랍니다.") is None
    finally:
        an._R435_ATTACHED_NOTE_REF = True


def test_find_dedupes():
    t = "상기 재무제표에 대한 주석은 첨부된 외부감사인의 검토보고서를 참조하시기 바랍니다."
    assert len(an.find_attached_note_refs([t, t, "관계없는 문장"])) == 1


def test_bases_to_fetch():
    cons = an.classify_sentence("※ 연결재무제표에 대한 주석은 첨부된 연결검토보고서를 참조하시기 바랍니다.")
    none = an.classify_sentence("상기 재무제표에 대한 주석은 첨부된 외부감사인의 검토보고서를 참조하시기 바랍니다.")
    # a reference naming 연결: needed when no consolidated note row, even if the separate notes are in the body
    assert an.bases_to_fetch([cons], {"separate": 80}) == {"consolidated"}
    assert an.bases_to_fetch([cons], {"consolidated": 5, "separate": 80}) == set()
    # a reference naming no basis: all notes, only when the body has no note row at all (R6: otherwise no guess)
    assert an.bases_to_fetch([none], {}) == {"consolidated", "separate"}
    assert an.bases_to_fetch([none], {"separate": 80}) == set()
