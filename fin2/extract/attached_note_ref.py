"""R435 (plan docs/plans/attached_report_notes_2026-12-19.md, step 2): does a filing's own text say that its financial
statement notes are in an attached audit / review report?

Pure text rule (no I/O, no DB). A hit is the trigger to fetch the attachment; the caller also requires that the body
yields no note rows. Only a sentence whose TOPIC is the notes as a whole counts ('상기 재무제표에 대한 주석은 첨부된
외부감사인의 검토보고서를 참조하시기 바랍니다', '본 연결재무제표에 대한 주석은 첨부된 연결감사보고서의 주석과 동일하오니...',
'첨부된 연결검토보고서 주석내용을 참조바랍니다'). A reference to ONE note or to a topic that merely mentions the notes
('중요한 소송사건은 첨부된 검토보고서의 주석을 참조', '자세한 내용은 첨부한 감사보고서 주석 12 ...', '유의점은 ... 주석사항과
동일') is not a trigger: the body has those notes itself (R6: no guess)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional

_R435_ATTACHED_NOTE_REF = True

_ATTACH = re.compile(r"첨부|별첨")
_AUDIT = re.compile(r"(감사|검토)\s*보고서")
_REFER = re.compile(r"참조|참고|동일|갈음|대체|확인")
# the sentence is about something narrower than 'the notes' (a summary, one note, a risk / litigation / policy topic)
_PARTIAL = re.compile(r"요약|간략|소송|유의점|유의하여|위험|우발|약정|정책|방침|담보|채무보증|수주|"
                      r"주석\s*\(?\s*\d|주\s*\d|[Nn]\s*[.)]|\d\s*[.)]\s*[가-힣]|'\s*\d+\.|\[\s*[^\]]*주석\s*\d")
# the grammatical subject is the notes: '(상기|본) (연결)재무제표에 대한 주석(사항|내용)은/는/이 ...'
_SUBJECT = re.compile(r"^[\W_]*[^.]{0,60}?주석\s*(?:사항|내용)?\s*(?:은|는|이|도)(?![가-힣])")
_NODE_MAX_LEN = 400


@dataclass(frozen=True)
class AttachedNoteRef:
    text: str
    attach_kind: str                 # 'audit' | 'review' | 'both' | 'unknown'
    basis_hint: Optional[str]        # 'consolidated' if the sentence names 연결, else None (decided later by the attachment title)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("&cr;", " ")).strip()


def classify_sentence(text: str) -> Optional[AttachedNoteRef]:
    """AttachedNoteRef when `text` says the whole notes are in an attached report, else None."""
    if not _R435_ATTACHED_NOTE_REF:
        return None
    t = re.sub(r"^\s*(?:\d{1,2}|[가-하])\s*[.)]\s*", "", _normalize(text))      # a leading '2.' / '가.' numbering is no sentence end
    if not t or len(t) > _NODE_MAX_LEN or "주석" not in t:
        return None
    m = _ATTACH.search(t)
    if m is None or not _AUDIT.search(t) or not _REFER.search(t):
        return None
    pre = t[:m.start()]
    if _PARTIAL.search(t):
        return None
    # the topic is the notes: the sentence starts with the attachment word ('첨부된 연결검토보고서 주석내용을 참조'), or
    # its subject is the notes
    topic_ok = re.fullmatch(r"[\W_]*(?:상기|본|위|당사의)?\s*", pre) is not None or _SUBJECT.search(t) is not None
    if not topic_ok:
        return None
    kinds = {k for k in ("감사" if "감사보고서" in t.replace(" ", "") else None, "검토" if "검토보고서" in t.replace(" ", "") else None) if k}
    kind = "both" if len(kinds) == 2 else ("audit" if kinds == {"감사"} else "review" if kinds == {"검토"} else "unknown")
    return AttachedNoteRef(text=t, attach_kind=kind, basis_hint="consolidated" if "연결" in t else None)


def find_attached_note_refs(texts: Iterable[str]) -> list[AttachedNoteRef]:
    """All trigger sentences among the text nodes of a document (document order, duplicates removed)."""
    seen: set[str] = set()
    out: list[AttachedNoteRef] = []
    for x in texts:
        r = classify_sentence(x)
        if r is not None and r.text not in seen:
            seen.add(r.text)
            out.append(r)
    return out


def bases_to_fetch(refs: Iterable[AttachedNoteRef], rows_by_basis: dict[str, int]) -> set[str]:
    """Which bases ('consolidated' / 'separate') need the attachment's notes.

    A reference that names 연결 asks for the consolidated notes: needed when the body has no consolidated note row (a filing
    can hold the separate notes itself and refer to the attachment for the consolidated ones). A reference that names no basis
    ('상기 재무제표에 대한 주석은 첨부된 ... 참조') asks for all notes: needed only when the body has no note row at all; with
    some rows present the basis cannot be told (R6), so nothing is fetched. The final basis of every fetched note is decided by
    the attachment's own title (the note node title does not say it: 예림당 20140829000403)."""
    out: set[str] = set()
    total = sum(rows_by_basis.get(b, 0) for b in ("consolidated", "separate"))
    for r in refs:
        if r.basis_hint == "consolidated":
            if rows_by_basis.get("consolidated", 0) == 0:
                out.add("consolidated")
        elif total == 0:
            out.update(("consolidated", "separate"))
    return out
