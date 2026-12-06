"""R416 - note tables of an old-layout document (2014-filed reports): the notes are plain paragraphs.

`parser.xml.section_detector.assign_note_tables_with_titles` loads note tables only under a
`<SECTION-n><TITLE>` classified as a consolidated / separate note section. Reports filed in 2014 print
`XI. 재무제표 등` as ONE section: statements and notes follow each other as `<P>`/`<SPAN>`/`<TABLE>` and the
note zones open with a printed line ('연결재무제표에 대한 주석', '별도재무제표에 대한 주석') that is not a
TITLE. The section pass returned {} for such a document, so `note_lines` had no row at all
(2014 Q1/H1/Q3: ~4,500 filings).

This walk reuses the legacy body reader's note-zone marker (`is_legacy_note_marker`, R403/R412) and the
note numbering of the section pass. A table that the body reader already took as a statement is not a note
table. Reading scope only - no value is changed (R0-2).
"""
from __future__ import annotations

import re
from typing import Optional

from fin2.extract.statement_titles import is_legacy_note_marker
from parser.xml.section_detector import (
    SEC_CONSOL_NOTE, SEC_LEGACY_FS, SEC_SEP_NOTE, _NUMBERED_NOTE_TITLE, _extract_note_heading,
    iter_section_elements,
)

_R416_LEGACY_NOTE_ZONES = True      # R416 switch (off = the section pass alone, as before)
R416_MIN_FY = 2014                  # first fiscal year read this way (user decision 2026-12-06)

_BASIS_PREFIX_LEN = 40
# R416-b: '3. 재무제표에 관한 주석가. 연결재무제표에 관한 주석' - a short printed line that says '관한' instead of '대한'
_ABOUT_SEG = r"(?:연결|별도)?재무제표에?관한주석(?:사항)?(?:-계속)?"
_ABOUT_MARKER_RE = re.compile(
    r"(?:(?:\d+|[가-하])\.)*" + _ABOUT_SEG + r"(?:(?:\d+|[가-하])\.(?:연결|별도)재무제표에?관한주석(?:사항)?)*")
_MARKER_MAX_LEN = 40                # a longer element is a sentence, never a zone heading


def _is_note_marker(text: str) -> bool:
    text = text.replace("[", "").replace("]", "")           # '2-2. [재무제표]에 대한 주석'
    if is_legacy_note_marker(text):
        return True
    compact = re.sub(r"\s+", "", text)
    return len(compact) <= _MARKER_MAX_LEN and _ABOUT_MARKER_RE.fullmatch(compact) is not None


def _marker_kind(text: str) -> Optional[str]:
    """Which note section a printed note marker opens: separate / consolidated / None (bare '주석').

    '재무제표에 대한 주석' without 연결 is the separate statements' notes (DART calls the separate
    statements plain '재무제표'); a bare '주석' opens nothing (R6, no guess).
    """
    head = re.sub(r"\s+", "", text.replace("[", "").replace("]", ""))[:_BASIS_PREFIX_LEN]
    if "별도" in head:
        return SEC_SEP_NOTE
    if "연결" in head:
        return SEC_CONSOL_NOTE
    if "재무제표" in head:
        return SEC_SEP_NOTE
    return None


def legacy_note_tables_with_titles(
    root, body_table_ids: set[int],
) -> dict[str, list[tuple]]:
    """{note section kind: [(TABLE, note_title), ...]} for an old-layout document, else {}.

    `body_table_ids` = `id()` of every table the body reader took as a statement (they are skipped).
    A bare '주석' marker (no 연결/별도) opens no zone - nothing is guessed (R6).
    """
    result: dict[str, list[tuple]] = {}
    current: Optional[str] = None
    note_title: Optional[str] = None
    note_no = 0
    for tag, el in iter_section_elements(root, SEC_LEGACY_FS):
        if tag == "TABLE":
            txt = " ".join("".join(el.itertext()).split())
            if len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt):
                # a one-cell heading table ('3 . 연결재무제표에 대한 주석') is the zone marker, not a note table
                kind = _marker_kind(txt)
                if kind != current:
                    note_title, note_no = None, 0
                current = kind
                continue
            if current is not None and id(el) not in body_table_ids:
                result.setdefault(current, []).append((el, note_title))
            continue
        txt = " ".join("".join(el.itertext()).split())
        if not txt:
            continue
        if _is_note_marker(txt):
            kind = _marker_kind(txt)
            if kind != current:                 # '재무제표에 대한 주석 - 계속' repeats the same zone: keep the numbering
                note_title, note_no = None, 0
            current = kind
            continue
        if current is None or tag not in ("P", "TITLE"):
            continue
        if tag == "TITLE":
            if _NUMBERED_NOTE_TITLE.match(txt) and len(txt) < 60:
                note_title = txt[:255]
                head = _extract_note_heading(txt)
                if head is not None:
                    note_no = head[0]
            continue
        head = _extract_note_heading(txt)
        if head is not None and head[0] > note_no:        # same monotonic guard as the section pass
            note_no, name = head
            note_title = f"{note_no}. {name}"[:255]
    return result
