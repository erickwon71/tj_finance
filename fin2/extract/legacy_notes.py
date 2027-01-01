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
    iter_section_elements, next_note_heading,
)

_R416_LEGACY_NOTE_ZONES = True      # R416 switch (off = the section pass alone, as before)
R416_MIN_FY = 2014                  # first fiscal year read this way (user decision 2026-12-06)

_BASIS_PREFIX_LEN = 40
# R416-b: '3. 재무제표에 관한 주석가. 연결재무제표에 관한 주석' - a short printed line that says '관한' instead of '대한'
_ABOUT_SEG = r"(?:연결|별도)?재무제표에?관한주석(?:사항)?(?:-계속)?"
_ABOUT_MARKER_RE = re.compile(
    r"(?:(?:\d+|[가-하])\.)*" + _ABOUT_SEG + r"(?:(?:\d+|[가-하])\.(?:연결|별도)재무제표에?관한주석(?:사항)?)*")
_MARKER_MAX_LEN = 40                # a longer element is a sentence, never a zone heading

# R416-c (2026-12-18): a document with NO printed note marker line at all (대양금속 20140530000315, 피에이치에이 20141128001675):
# the notes follow the statements directly as numbered paragraphs. After a statement table, a numbered heading that opens
# the notes ('1. 일반사항', '2. 유의적인 회계정책', '2. 연결재무제표 작성기준 및 중요한 회계정책') opens a zone; the next
# statement table closes it. The zone kind (consolidated / separate) is the kind of the statement table just before.
_R416C_IMPLICIT_ZONES = True
_R416C_GENERIC_OPENER = True        # R416-c2: any numbered note heading right after the statements opens the zone (see _implicit_opener)
_GENERIC_OPEN_MAX_NO = 10          # the opening heading carries a small note number (the first notes: 1..10)
_IMPLICIT_START = re.compile(
    r"^\s*\d{1,2}\s*[.．]\s*(?:\(주\d?\)\s*)?(?:연결\s*)?(?:"
    r"일반\s*사항|일반적인\s*사항|회사의\s*개요|지배기업의\s*개요|보고기업|"
    r"(?:연결\s*)?재무제표\s*(?:의\s*)?작성\s*기준|(?:유의적인|중요한)\s*회계\s*정책|회계\s*정책)")
# a note opening printed in ONE paragraph behind its zone label: '가.(별도)재무제표의 대한 주석1. 회사의 개요평화정공주식회사...'
_IMPLICIT_START_LONG = re.compile(
    r"^\s*(?:[가-하]\s*[.)]\s*)?\(?\s*(?:연결|별\s*도|개\s*별)?\s*\)?\s*재무제표\s*(?:의|에)?\s*(?:대한|관한)?\s*주석\s*"
    r"\d{1,2}\s*[.．]\s*(?:일반\s*사항|회사의\s*개요|지배기업의\s*개요)")
_STATEMENT_NAME = re.compile(r"재무상태표|손익계산서|포괄손익|자본변동표|현금흐름표|이익잉여금처분|결손금처리")
_STATEMENT_KIND_HEAD = re.compile(r"^\s*\d{0,2}\s*[.．]?\s*\(?\s*(연결|별\s*도|개\s*별)?\s*\)?\s*재무제표\s*$")
# a statement title table ('재무상태표 제 30 기 3분기말 ...') is a statement even when the body reader did not take it
_STATEMENT_TITLE_TABLE = re.compile(
    r"^(?:연결\s*)?(?:재무상태표|(?:포괄)?손익계산서|자본변동표|현금흐름표|이익잉여금처분계산서|결손금처리계산서)\s*제\s*\d+\s*기")


# R434-b: a note zone marker printed with a bullet symbol or enumerator and without '에 대한': '▣연결재무제표 주석'
# (에이스테크 20140530000327), '가. 연결재무제표의 대한 주석', 'Ⅰ. 연결재무제표에 관한 주석', '◆ 별도재무제표 주석',
# '1. 당반기 연결재무제표 주석', '2. 별도재무제표 등의 대한 주석': optional enumerators/symbols, optional period word,
# 연결/별도/개별 + 재무제표, a linking word, 주석 - nothing else on the line. A line naming BOTH bases ('연결재무제표 및
# 별도재무제표의 주석') and a bare '주석' stay no marker (R6).
_R434B_SYMBOL_MARKER = True
_SYMBOL_MARKER_RE = re.compile(
    r"(?:(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ]+\.|\d+[.)]|\([0-9가-하]\)|[가-하][.)]|[▣■□◆◇●○◎▶▷※★☆])\s*)*"
    r"(?:당반기|당분기|당기|당)?(?:연결|별도|개별)?재무제표(?:등)?(?:에대한|의대한|에관한|의)?주석(?:사항)?(?:등)?(?:-계속)?")
# R515-b: '1) 연결 제무제표 주석' / '2) 별도 제무제표 주석' (지엔씨에너지 20141124000082) - the misprint of 재무제표, basis printed.
# Not '제무제표에 대한 주석사항': there the next line sends the reader to the attached report (유나이티드 20140829000363).
_R515B_MISPRINTED_MARKER = True
_MISPRINTED_MARKER_RE = re.compile(r"(?:(?:\d+|[가-하])[.)])*(?:연결|별도|개별)제무제표주석")


# R529 (2027-01-01): note headings numbered with the word itself: '주석1) 재무제표 작성기준', '주석2) ...', '주석3) 위험관리' (일신석재
# 20141113000370). None of the heading patterns knew the form, so the document counted as one without any note heading: R491
# opened no zone and the zero-row guard (R498) then deleted the loaded note rows. The word is dropped before the heading
# patterns are tried; the closing bracket is required, so a reference ('주석 16 참조', '주석 6. 재고자산을 참조') is no heading.
_R529_NOTE_WORD_NUMBER = True
_NOTE_WORD_NUMBER = re.compile(r"^\s*주석\s*(\d{1,2})\s*[)）]\s*(?=[가-힣])")


def _plain_heading(txt: str) -> str:
    """R529: '주석1) 재무제표 작성기준' -> '1. 재무제표 작성기준'; any other text is returned unchanged."""
    return _NOTE_WORD_NUMBER.sub(r"\1. ", txt, count=1) if _R529_NOTE_WORD_NUMBER else txt


# R529: the next heading may be glued to the end of the paragraph before it ('... 근거를 사용하였습니다. 주석2) 유의적인 회계정책').
_NOTE_WORD_NUMBER_TAIL = re.compile(r"[.다]\s*주석\s*(\d{1,2})\s*[)）]\s*([가-힣][가-힣\s]{1,29})$")


def _zone_heading(txt: str) -> str:
    """R529, inside an open zone only: the heading that governs what FOLLOWS this paragraph, else the text itself."""
    m = _NOTE_WORD_NUMBER_TAIL.search(txt) if _R529_NOTE_WORD_NUMBER else None
    return f"{m.group(1)}. {m.group(2)}" if m else _plain_heading(txt)


def _is_note_marker(text: str, symbol: bool = True) -> bool:
    text = text.replace("[", "").replace("]", "")           # '2-2. [재무제표]에 대한 주석'
    if is_legacy_note_marker(text):
        return True
    compact = re.sub(r"\s+", "", text)
    if len(compact) <= _MARKER_MAX_LEN and _ABOUT_MARKER_RE.fullmatch(compact) is not None:
        return True
    if symbol and _R515B_MISPRINTED_MARKER and _MISPRINTED_MARKER_RE.fullmatch(compact) is not None:
        return True
    # R434-b: '▣연결재무제표 주석' / '▣별도재무제표 주석' (a bullet symbol, no '에 대한') is the printed zone marker too
    return (symbol and _R434B_SYMBOL_MARKER and len(compact) <= _MARKER_MAX_LEN and _SYMBOL_MARKER_RE.fullmatch(compact) is not None
            and not re.search(r"연결.*별도|별도.*연결", compact))


# R521 (2027-01-01): a bare '주석' printed in its own tag INSIDE a longer paragraph is a word of that paragraph, no zone
# heading: '... 정책에 대한 설명은 <SPAN>주석</SPAN> 33에 기술하였습니다' (모아텍 20141128001632) closed the consolidated
# zone at note 12, and the split heading '2. 연결재무제표 <SPAN>주석</SPAN>' (20141112000313) closed the zone it had just opened.
_R521_NOTE_WORD_FRAGMENT = True


def is_note_word_fragment(tag: str, el, text: str) -> bool:
    """Is this SPAN a marker that names no basis ('주석') and only a part of the paragraph around it?"""
    if not _R521_NOTE_WORD_FRAGMENT or tag.upper() != "SPAN" or _marker_kind(text) is not None:
        return False
    para = next((a for a in el.iterancestors() if isinstance(a.tag, str) and a.tag.upper() == "P"), None)
    if para is None:
        return False
    whole = "".join(para.itertext()).replace("&cr;", " ")
    return re.sub(r"\s+", "", whole) != re.sub(r"\s+", "", text)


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
    if "재무제표" in head or "개별제무제표" in head:
        return SEC_SEP_NOTE
    return None


def _has_note_marker(elements, symbol: bool = True, skip: frozenset | set = frozenset()) -> bool:
    for tag, el in elements:
        if id(el) in skip:                                 # R523
            continue
        txt = " ".join("".join(el.itertext()).split())
        if txt and len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt, symbol) and _marker_kind(txt) is not None:
            return True          # a bare '주석' opens nothing (R6), so it is no marker
    return False


# R515 (2027-01-01): the zone marker and the first note may be printed in ONE paragraph ('4. 재무제표에 대한 주석4.1. 일반사항
# 서울옵토디바이스주식회사(이하 ...': 서울바이오시스 20140515000140). The 40-character limit of `_has_note_marker` (R434) sent
# such a document to the marker-less path, which found nothing. Only a marker followed directly by an enumerated heading
# counts; a sentence that sends the reader to an attached report is never one.
_R515_GLUED_MARKER = True
_GLUED_MARKER_RE = re.compile(
    r"(?:(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ]+\.|\d+[.)]|[가-하][.)]|※)*)\(?(?:연결|별도|개별)?\)?재무제표에?대한주석(?:사항)?[=\-]*"
    r"(?:\(?\d{1,2}[.)]|[가-하][.)])")
_REFERENCE_WORD = re.compile(r"첨부|별첨|참조|참고|생략|동일")
_REFERENCE_SPAN = 110               # printed characters in which a reference sentence names the other document


def _is_reference_sentence(txt: str) -> bool:
    """'※ 재무제표에 대한 주석은 첨부된 검토보고서를 참조하시기 바랍니다': a marker phrase, but the notes are elsewhere."""
    return len(txt) > _MARKER_MAX_LEN and _is_note_marker(txt) and _REFERENCE_WORD.search(txt[:_REFERENCE_SPAN]) is not None


def _is_glued_marker(txt: str) -> bool:
    return (_R515_GLUED_MARKER and len(txt) > _MARKER_MAX_LEN and _GLUED_MARKER_RE.match(re.sub(r"\s+", "", txt[:200])) is not None
            and not _is_reference_sentence(txt) and _marker_kind(txt) is not None)


def _has_glued_marker(elements) -> bool:
    return any(tag in ("P", "TITLE") and _is_glued_marker(" ".join("".join(el.itertext()).split())) for tag, el in elements)


def notes_only_referred(root) -> bool:
    """R516: does the section print no notes of its own, only sentences sending the reader to another report?

    True needs a reference sentence and NO note marker (short or glued) and NO note heading anywhere in the section."""
    return only_referred(iter_section_elements(root, SEC_LEGACY_FS))


def only_referred(elements, clean=None) -> bool:
    """`notes_only_referred` on the section elements (`clean`: see `_implicit_zones`; the machine shares this test)."""
    referred = False
    for tag, el in elements:
        raw = "".join(el.itertext())
        txt = " ".join((clean(raw) if clean else raw).split())
        if tag == "TABLE":
            if len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt) and _marker_kind(txt) is not None:
                return False                               # a one-cell heading table is a marker too (R416)
        elif _is_reference_sentence(txt):
            referred = True
        elif len(txt) > _MARKER_MAX_LEN and "주석" in txt[:_MARKER_MAX_LEN] and _REFERENCE_WORD.search(txt[:_REFERENCE_SPAN]):
            continue                                       # '1) 연결재무제표에 관한 주석- ... 검토보고서의 주석을 참고하여 주시기 바랍니다'
        elif ((_is_note_marker(txt) and _marker_kind(txt) is not None) or _NOTE_ONLY_HEADING.match(_plain_heading(txt))
              or _IMPLICIT_START_LONG.match(txt)):
            return False
    return referred


# R491 (2026-12-30): the report's own "other matters" block may be printed right after the statements
# ('2. 기타 회계정보에 관한 사항', '2. 대손충당금 설정현황', '3. 기타 1. 채무증권 발행실적': 비츠로테크
# 20131114001233, SGA솔루션즈 20140214000197, 인터엠 20140214000363) while the notes are only in the attachment.
# Its numbered headings are no notes: a document that prints such a block and NO note heading anywhere opens no
# zone at a GENERIC numbered heading. With any note heading in the document nothing changes.
_R491_OTHER_MATTERS_BLOCK = True
_NOTE_ONLY_HEADING = re.compile(                            # '3.1 일반 사항', '3. 3 중요한 회계추정' too
    r"^\s*\d{1,2}\s*[.．)](?:\s*\d{1,2}\s*[.．)]?){0,2}\s*(?:\(주\d?\)\s*)?(?:(?:연결|별도)\s*)?(?:"
    r"재무제표\s*(?:의|에\s*대한|에\s*관한)?\s*주석(?!.{0,60}(?:첨부|참조))|"   # not 'see the attached notes'
    r"일반\s*사항|일반적인\s*사항|(?:회사|지배\s*기업)의\s*개요|보고\s*기업|(?:유의적인|중요한)\s*회계|"
    r"(?:재무제표\s*(?:의\s*)?)?작성\s*기준|범주별|금융\s*상품|현금\s*및\s*현금|유형\s*자산|무형\s*자산|법인세|"
    r"자본금|차입금|확정\s*급여|퇴직\s*급여|종업원\s*급여|특수\s*관계|우발|재무\s*위험|판매비|비용의\s*성격|주당)")
# unnumbered note text the block never prints ('-. 순확정급여부채', 20140813000396)
_NOTE_ONLY_WORDING = re.compile(r"확정\s*급여\s*(?:부채|채무)")
_OTHER_MATTERS_HEADING = re.compile(
    r"^\s*\d{1,2}\s*[.．]\s*(?:"
    r"기타\s*(?:회계|재무)\s*(?:정보|에\s*관한\s*사항|사항)|"
    r"대손\s*충당금\s*(?:①|(?:의\s*)?설정)|"
    r"(?:기타\s*\d\s*[.．]\s*)?(?:채무\s*증권|기업\s*어음\s*증권)\s*(?:의\s*)?발행\s*실적)")


# R504 (2026-12-31): when a standard note opening is printed behind it, the block heading itself is no note opening
# section ('1. 회계정보에 관한 사항 가. 대손충당금 설정현황' ... '1. 당사의 개요' ... '2. 재무제표 작성기준':
# 오리엔트정공 20140515001594). The zone then opens at the first real note heading behind the block.
_R504_BLOCK_HEADING_OPENS_NOTHING = True
_ACCOUNTING_INFO_HEADING = re.compile(r"^\s*\d{1,2}\s*[.．]\s*(?:회계|재무)\s*정보에\s*관한\s*사항")
# R504: '1. 당사의 개요' opens the notes like '1. 회사의 개요' - only behind the block (its shareholder table is a note table)
_OUR_COMPANY_START = re.compile(r"^\s*\d{1,2}\s*[.．]\s*당사의\s*개요")


def _note_opening_follows_block(elements, clean=None) -> bool:
    """R504: a standard note-opening heading is printed BEHIND the accounting-information block. Without one the block
    may itself carry the notes (브이티 20140515001138) or the notes start at a sub-number ('3.1.1', 광진실업
    20140814000037), so nothing is changed there."""
    block = False
    for tag, el in elements:
        if tag not in ("P", "TITLE"):
            continue
        raw = "".join(el.itertext())
        txt = " ".join((clean(raw) if clean else raw).split())
        if block and (_IMPLICIT_START.match(txt) or _IMPLICIT_START_LONG.match(txt) or _OUR_COMPANY_START.match(txt)):
            return True
        block = block or bool(_ACCOUNTING_INFO_HEADING.match(txt))
    return False


def _implicit_opener(txt: str, generic: bool = True, skip_blocks: bool = False) -> bool:
    if _IMPLICIT_START.match(txt) or _IMPLICIT_START_LONG.match(txt):
        return True
    if not (generic and _R416C_GENERIC_OPENER):
        return False
    if skip_blocks and _ACCOUNTING_INFO_HEADING.match(txt):
        return False
    head = _extract_note_heading(txt)
    return head is not None and head[0] <= _GENERIC_OPEN_MAX_NO and len(txt) <= 400


def _other_matters_only(elements, clean=None) -> bool:
    """R491: the section prints an "other matters" block heading and no note heading at all."""
    block = False
    for tag, el in elements:
        if tag not in ("P", "TITLE"):
            continue
        raw = "".join(el.itertext())
        txt = " ".join((clean(raw) if clean else raw).split())
        if _NOTE_ONLY_HEADING.match(_plain_heading(txt)) or _IMPLICIT_START_LONG.match(txt) or _NOTE_ONLY_WORDING.search(txt):
            return False
        block = block or bool(_OTHER_MATTERS_HEADING.match(txt))
    return block


def _implicit_zones(elements, body_table_ids: set[int], fixed_kind: Optional[str] = None,
                    clean=None, generic: bool = True) -> dict[str, list[tuple]]:
    """R416-c: zones opened by a numbered note-opening heading that follows statement tables (see the switch comment).

    The zone kind is the kind of the statement tables printed since the previous zone; when both kinds were printed
    (all statements first, the notes of both kinds after them: 대양금속 20140530000315) the kind is ambiguous and no
    zone is opened - nothing is guessed (R6)."""
    result: dict[str, list[tuple]] = {}
    current: Optional[str] = None
    kinds: set[str] = {fixed_kind} if fixed_kind else set()   # kinds of the titled statement tables since the previous zone
    note_title: Optional[str] = None
    note_no = 0
    if generic and _R491_OTHER_MATTERS_BLOCK and _other_matters_only(elements, clean):
        generic = False
    after_block = _R504_BLOCK_HEADING_OPENS_NOTHING and _note_opening_follows_block(elements, clean)   # R504
    skip_blocks = generic and after_block
    word_numbered = False                                          # R529: the open zone numbers its notes '주석1)', '주석2)'
    for tag, el in elements:
        raw = "".join(el.itertext())
        txt = " ".join((clean(raw) if clean else raw).split())     # `clean`: a tree that keeps '&cr;' as text (the machine)
        if tag == "TABLE":
            if id(el) in body_table_ids or _STATEMENT_TITLE_TABLE.match(txt[:40]):
                head = txt[:30]
                if current is not None:
                    kinds = {fixed_kind} if fixed_kind else set()     # a statement table ends the notes of the block before it
                    current = None
                if _STATEMENT_NAME.search(head) and not fixed_kind:   # only a titled statement table sets the kind; its numbers-only twin does not
                    kinds.add(SEC_CONSOL_NOTE if "연결" in head else SEC_SEP_NOTE)
                continue
            if current is not None:
                result.setdefault(current, []).append((el, note_title))
            continue
        if not txt:
            continue
        if tag == "P" and len(txt) <= _MARKER_MAX_LEN:
            m = _STATEMENT_KIND_HEAD.match(txt)
            if m and not fixed_kind:            # '1. 연결재무제표' / '2. 재무제표' block heading
                if current is not None:
                    kinds = set()
                current = None
                kinds.add(SEC_CONSOL_NOTE if m.group(1) == "연결" else SEC_SEP_NOTE)
                continue
        if current is None:
            if len(kinds) == 1 and tag in ("P", "TITLE") and (
                    _implicit_opener(_plain_heading(txt), generic, skip_blocks) or (after_block and _OUR_COMPANY_START.match(txt))):
                current, note_title, note_no = next(iter(kinds)), None, 0
                word_numbered = _plain_heading(txt) != txt
            else:
                continue
        elif word_numbered and tag in ("P", "TITLE") and _OTHER_MATTERS_HEADING.match(txt):
            # R529: a plain '1. 대손충당금 설정현황' is outside that numbering: the report's own block starts, the notes are over
            current, generic = None, False
            continue
        if tag not in ("P", "TITLE"):
            continue
        txt = _zone_heading(txt)                               # R529
        if tag == "TITLE":
            if _NUMBERED_NOTE_TITLE.match(txt) and len(txt) < 60:
                note_title = txt[:255]
                head = _extract_note_heading(txt)
                if head is not None:
                    note_no = head[0]
            elif len(txt) < 60 and (head := next_note_heading(txt, note_no)) is not None:      # R522
                note_no, note_title = head[0], f"{head[0]}. {head[1]}"[:255]
            continue
        head = next_note_heading(txt, note_no)
        if head is not None and head[0] > note_no:
            note_no, name = head
            note_title = f"{note_no}. {name}"[:255]
    return result


# R523 (2027-01-01): a printed line that only SENDS the reader to the attached report is no zone marker, whatever its length or
# tag: the one-cell table '별첨 연결재무제표에 대한 주석 참조' under every statement (아시아종묘 20141229000301: cash flow statement and
# balance sheet read as notes), the SPAN '2. 재무제표에 대한 주석' inside the paragraph '2. 재무제표에 대한 주석- ... 검토보고서의 주석을
# 참고하시기 바랍니다' (비에이치아이 20140828000624: bad debt, inventory and debt securities tables read as notes), and a marker line
# whose next line is such a sentence. It closes an open zone; only a standard note opening ('1. 회사의 개요') behind it opens one again.
_R523_REFERENCE_IS_NO_MARKER = True
# '재무제표에 대한 주석 17을 참조' quotes one note from inside the notes: it refers to nothing outside
_QUOTES_ONE_NOTE = re.compile(r"주석\(?\d+(?:[^\d.]|$)")
# only ANOTHER document counts: 'III. 재무에 관한 사항을 참조' (20140530001750) and '- 계속 34. 현금흐름표 ... 동일합니다' (20140515000393)
# stand in front of, or inside, notes printed in this very section
_OTHER_DOCUMENT = re.compile(r"첨부|별첨|(?:검토|감사)\s*보고")
# a note subject behind a reference line: some notes are printed here after all ('- . 유형자산', 20140813000396). Bad debt, inventory
# and debt securities are left out: the report form prints those itself.
_NOTE_SUBJECT = re.compile(
    r"^[\s\d().\-·가-하]{0,10}?(?:유형\s*자산|무형\s*자산|투자\s*부동산|현금\s*및\s*현금|차입금|범주별|금융\s*상품의|법인세|퇴직\s*급여|"
    r"확정\s*급여|특수\s*관계|우발|영업\s*부문|부문\s*정보|부문별|주당|자본금|판매비|비용의\s*성격|관계\s*기업|종속\s*기업|연결\s*대상)")
# R523-b: the report form's own tables of issued debt securities ('5. 채무증권 발행실적 등') are never notes
_R523B_DEBT_FORM_TABLES = True
_DEBT_FORM_TABLE = re.compile(
    r"(?:\(기준일:[^()]{0,30}\))?(?:\(단위:[^()]{0,20}\))?(?:발행회사증권종류발행방법발행일자|잔여만기(?:10일이하10일초과|1년이하1년초과))")


def _text_of(el, clean=None) -> str:
    raw = "".join(el.itertext())
    return " ".join((clean(raw) if clean else raw).split())


def _sends_elsewhere(txt: str) -> bool:
    return (_is_note_marker(txt) and _REFERENCE_WORD.search(txt[:_REFERENCE_SPAN]) is not None
            and _OTHER_DOCUMENT.search(txt[:_REFERENCE_SPAN]) is not None
            and _QUOTES_ONE_NOTE.search(re.sub(r"\s+", "", txt[:_REFERENCE_SPAN])) is None)


def reference_marks(elements, clean=None) -> tuple[set[int], set[int]]:
    """R523: (`id()` of the elements that send the reader elsewhere, `id()` of the marker elements that belong to them)."""
    closing: set[int] = set()
    ignored: set[int] = set()
    if not _R523_REFERENCE_IS_NO_MARKER:
        return closing, ignored
    fresh: list = []                                       # marker lines with no text or table behind them yet
    for tag, el in elements:
        if id(el) in ignored:
            continue
        txt = _text_of(el, clean)
        if not txt:
            continue
        if tag == "TABLE" and len(txt) > _MARKER_MAX_LEN:
            fresh = []
        elif _sends_elsewhere(txt):
            closing.add(id(el))
            ignored.update(id(d) for d in el.iterdescendants())
            ignored.update(id(d) for m in fresh for d in m.iter())
            fresh = []
        elif len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt) and _marker_kind(txt) is not None:
            fresh.append(el)
        elif fresh and len(txt) <= _REFERENCE_SPAN and _OTHER_DOCUMENT.search(txt) and _REFERENCE_WORD.search(txt):
            closing.add(id(el))
            ignored.update(id(d) for d in el.iterdescendants())
            ignored.update(id(d) for m in fresh for d in m.iter())
            fresh = []
        elif not any(el in m.iterdescendants() for m in fresh):
            fresh = []
    return closing, ignored


def ignored_marker_kind(txt: str) -> Optional[str]:
    """R523: the basis a marker line inside a reference names ('2. 재무제표에 대한 주석' of '... 연결재무제표 및 재무제표에 대한 주석은 첨부된 ...')."""
    return _marker_kind(txt) if len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt) else None


def reopens_notes(txt: str) -> bool:
    """R523: a note opening or a note subject printed behind a reference line: notes are in this document after all."""
    return bool(_IMPLICIT_START.match(txt) or _IMPLICIT_START_LONG.match(txt) or _OUR_COMPANY_START.match(txt)
                or _NOTE_SUBJECT.match(txt))


def is_debt_form_table(table) -> bool:
    """R523-b: a '채무증권 발행실적' / '미상환 잔액' table of the report form, by its fixed printed header."""
    return _R523B_DEBT_FORM_TABLES and _DEBT_FORM_TABLE.match(re.sub(r"\s+", "", "".join(table.itertext()))[:120]) is not None


def _legacy_core(
    root, body_table_ids: set[int], symbol: bool,
) -> dict[str, list[tuple]]:
    """{note section kind: [(TABLE, note_title), ...]} for an old-layout document, else {}.

    `body_table_ids` = `id()` of every table the body reader took as a statement (they are skipped).
    A bare '주석' marker (no 연결/별도) opens no zone - nothing is guessed (R6).
    """
    result: dict[str, list[tuple]] = {}
    current: Optional[str] = None
    note_title: Optional[str] = None
    note_no = 0
    elements = iter_section_elements(root, SEC_LEGACY_FS)
    implicit: dict[str, list[tuple]] = {}
    glued = False
    closing, ignored = reference_marks(elements)           # R523
    if _R416C_IMPLICIT_ZONES and not _has_note_marker(elements, symbol, closing | ignored):
        # a document whose only markers were references opens at a standard note opening, never at '3. 대손충당금 설정현황'
        # (also when every reference is a long sentence: 동부증권 20140814001137 '3. 대 손충당금 설정 현황')
        prints_notes = any(tag in ("P", "TITLE") and reopens_notes(_text_of(el)) for tag, el in elements)
        was_marked = _has_note_marker(elements, symbol)    # True only when R523 took the markers away
        referred_only = _R523_REFERENCE_IS_NO_MARKER and (was_marked or (only_referred(elements) and not prints_notes))
        implicit = _implicit_zones(elements, body_table_ids, generic=not referred_only)
        glued = _has_glued_marker(elements)                # R515
        if not glued and not (was_marked and prints_notes):
            return implicit
    referred: Optional[str] = None                         # R523: basis of the last reference line
    for tag, el in elements:
        if id(el) in ignored:
            referred = ignored_marker_kind(_text_of(el)) or referred
            continue
        if id(el) in closing:
            referred = _marker_kind(_text_of(el)) or current or referred
            current, note_title, note_no = None, None, 0
            continue
        if tag == "TABLE":
            txt = " ".join("".join(el.itertext()).split())
            if len(txt) <= _MARKER_MAX_LEN and _is_note_marker(txt, symbol):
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
        if glued and _is_reference_sentence(txt):          # R515: the notes of this basis are in another report
            current = None
            continue
        if _is_note_marker(txt, symbol):
            if is_note_word_fragment(tag, el, txt):        # R521
                continue
            kind = _marker_kind(txt)
            if kind != current:                 # '재무제표에 대한 주석 - 계속' repeats the same zone: keep the numbering
                note_title, note_no = None, 0
            current = kind
            continue
        if current is None and referred is not None and tag in ("P", "TITLE") and reopens_notes(txt):
            current = referred                             # R523
        if current is None or tag not in ("P", "TITLE"):
            continue
        txt = _zone_heading(txt)                               # R529
        if tag == "TITLE":
            if _NUMBERED_NOTE_TITLE.match(txt) and len(txt) < 60:
                note_title = txt[:255]
                head = _extract_note_heading(txt)
                if head is not None:
                    note_no = head[0]
            elif len(txt) < 60 and (head := next_note_heading(txt, note_no)) is not None:      # R522
                note_no, note_title = head[0], f"{head[0]}. {head[1]}"[:255]
            continue
        head = next_note_heading(txt, note_no)
        if head is not None and head[0] > note_no:        # same monotonic guard as the section pass
            note_no, name = head
            note_title = f"{note_no}. {name}"[:255]
    for kind, tables in implicit.items():                  # R515: a basis without a glued marker keeps its implicit zone
        result.setdefault(kind, tables)
    return result


def legacy_note_tables_with_titles(
    root, body_table_ids: set[int],
) -> dict[str, list[tuple]]:
    """R416 + R434. R434-b adds the symbol/enumerator marker forms; a document that gains such a marker used to be read by
    the marker-less path (R416-c) and may have a zone only that path found (20140515001107: the consolidated notes carry
    no marker, the separate notes carry '2) 별도 재무제표 주석'). Nothing found before is dropped: a basis the new
    reading does not produce keeps the tables of the old reading."""
    res = _legacy_core(root, body_table_ids, True)
    if _R434B_SYMBOL_MARKER:
        old = _legacy_core(root, body_table_ids, False)
        for kind, tables in old.items():
            if kind not in res:
                res[kind] = tables
    kept = {kind: [t for t in tables if not is_debt_form_table(t[0])] for kind, tables in res.items()}     # R523-b
    return {kind: tables for kind, tables in kept.items() if tables}
