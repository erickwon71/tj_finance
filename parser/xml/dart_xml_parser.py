"""
DART XML 파서 — 메인 오케스트레이터

파일 포맷 자동 감지:
  - dart4.xsd (FORMULA-VERSION ≥ 5.x) → Track A: ACODE 기반 추출
  - dart3.xsd 이하                     → Track B: TITLE+텍스트 기반

출력: ParseResult (facts 리스트 + 메타데이터)
"""
import bisect
import re
from dataclasses import dataclass, field
from html.entities import name2codepoint
from datetime import date
from pathlib import Path
from typing import Optional

from loguru import logger
from lxml import etree

from parser.common.account_mapper import get_mapper, MappingResult
from parser.common.amount_normalizer import (
    parse_amount, normalize_account_name, detect_unit_multiplier
)
from parser.xml.section_detector import (
    detect_sections, find_section_tables,
    detect_unit_from_section, detect_periods_from_header,
    find_summary_tables,
)
from parser.xml.table_extractor import extract_rows, RowData
from parser.xml.note_extractor import extract_da_from_cf_notes, NoteDAFact


# ── 데이터 구조 ───────────────────────────────────────────────────────

@dataclass
class FactRow:
    """파싱된 단일 재무 항목"""
    fs_type: str            # BS_C / IS_C / CF_C / BS_S / IS_S / CF_S / NOTE_C / NOTE_S
    statement_type: str     # 'consolidated' / 'separate'
    period_type: str        # 'annual' / 'cumulative_ytd' / 'point_in_time'
    account_code: str       # 표준 코드 또는 "unknown.xxx"
    account_name_raw: str   # 원문 계정과목명
    period_end: Optional[date]
    fiscal_year: int
    fiscal_period: str      # FY / H1 / Q1 / Q3
    amount: Optional[int]   # 원 단위 (None=공란)
    col_index: int          # 0=당기, 1=전기, 2=전전기
    row_order: int
    is_subtotal: bool
    unit_multiplier: int
    source_format: str      # 'xbrl_acode' / 'xml_text'
    extraction_confidence: float
    parser_track: str       # 'A' / 'B'
    source_ref: Optional[str] = None   # 원본 위치: PDF='p42/t3/r5', XBRL='IS_C/ACODE', XML='BS_S/r12'


@dataclass
class ParseResult:
    """파싱 결과"""
    rcept_no: str
    corp_code: str
    fiscal_year: int
    fiscal_period: str
    report_type: str         # annual / half / quarter
    fin_type: str            # A(연결있음) / B(별도만)
    is_ifrs: bool
    unit_multiplier: int     # 1 또는 1000
    parser_track: str        # 'A' / 'B'
    facts: list[FactRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    parse_status: str = "pending"   # success / partial / failed
    # unknown 계정 추적 (financial_facts에는 저장 안 되지만 unknown_accounts에는 기록)
    # {normalized_name: {"fs_type": ..., "count": ...}}
    unknown_accounts_seen: dict = field(default_factory=dict)


# ── 파서 메인 ─────────────────────────────────────────────────────────

def parse_dart_xml(
    file_path: Path,
    rcept_no: str,
    corp_code: str,
    fiscal_year: int,
    fiscal_period: str,
    report_type: str,
) -> ParseResult:
    """
    단일 DART XML 파일을 파싱해 ParseResult를 반환한다.

    Args:
        file_path:    XML 파일 경로
        rcept_no:     DART 접수번호
        corp_code:    DART 기업코드
        fiscal_year:  회계연도
        fiscal_period: FY / H1 / Q1 / Q3
        report_type:  annual / half / quarter
    """
    result = ParseResult(
        rcept_no=rcept_no,
        corp_code=corp_code,
        fiscal_year=fiscal_year,
        fiscal_period=fiscal_period,
        report_type=report_type,
        fin_type="B",
        is_ifrs=True,
        unit_multiplier=1,
        parser_track="B",
    )

    try:
        # ── XML 파싱 (malformed + 인코딩 자동 감지) ───────────────────
        root = _parse_xml_file(file_path)
        if root is None:
            result.parse_status = "failed"
            result.errors.append("XML 루트 요소 없음")
            return result

        # ── 메타데이터 추출 ───────────────────────────────────────────
        _extract_meta(root, result)

        # ── Track 결정 ────────────────────────────────────────────────
        track = _detect_track(root)
        result.parser_track = track

        if track == "A":
            _parse_track_a(root, result)
            # Track A는 _ACODE_TO_STANDARD에 있는 핵심 항목만 추출.
            # Track B도 함께 실행해 텍스트 기반 한국어 계정 보완 (특히 감가상각 등).
            # 중복 항목은 DB upsert 시 extraction_confidence 높은 쪽(Track A=1.0)이 우선.
            _parse_track_b(root, result, fiscal_year, fiscal_period)
        else:
            _parse_track_b(root, result, fiscal_year, fiscal_period)

        # ── NOTE 추출: 현금흐름표 주석 D&A ───────────────────────────────
        # 연간 보고서에만 적용 (분기/반기 주석은 전기 데이터 중복 위험)
        if fiscal_period == "FY":
            _extract_note_da(root, result, fiscal_year)

        # ── 결과 집계 ──────────────────────────────────────────────────
        # 핵심 재무제표 fact만으로 품질 판정 (NOTE 섹션 제외)
        # NOTE 항목은 복잡한 주석 구조로 unknown 비율이 높아 판정을 왜곡함
        core_mapped = sum(
            1 for f in result.facts
            if not f.fs_type.startswith("NOTE")
               and not f.account_code.startswith("unknown.")
        )
        # unknown.* skip 방식: 미매핑 계정은 result.facts 대신 unknown_accounts_seen에 기록
        # 품질 판정 시 unknown_accounts_seen의 비-NOTE 미매핑 계정도 포함
        core_unknown_from_seen = sum(
            info["count"]
            for info in result.unknown_accounts_seen.values()
            if not info.get("fs_type", "").startswith("NOTE")
        )
        # 레거시 방식(unknown.* 여전히 result.facts에 있는 경우)도 처리
        core_unknown_from_facts = sum(
            1 for f in result.facts
            if not f.fs_type.startswith("NOTE")
               and f.account_code.startswith("unknown.")
        )
        core_unknown = core_unknown_from_seen + core_unknown_from_facts
        core_total   = core_mapped + core_unknown

        if result.facts or core_unknown > 0:
            unknown_ratio = core_unknown / core_total if core_total else 1.0

            # 핵심 재무제표 항목이 아예 없으면 실패/부분
            if core_total == 0:
                result.parse_status = "partial"
                result.errors.append("핵심 재무제표(BS/IS/CF) 항목 없음")
            elif unknown_ratio > 0.5:
                result.parse_status = "partial"
            else:
                result.parse_status = "success"

            logger.debug(
                f"  품질 [{result.rcept_no}]: 핵심facts={core_total} "
                f"unknown={core_unknown} ({unknown_ratio:.0%})"
            )
        else:
            result.parse_status = "failed" if result.errors else "partial"
            result.errors.append("추출된 재무 항목 없음")

    except Exception as e:
        logger.error(f"파싱 오류 [{rcept_no}]: {e}")
        result.parse_status = "failed"
        result.errors.append(str(e))

    return result


# ── 원문 이스케이프 복구 (2026-07-29) ────────────────────────────────────────
# DART XML 은 특수문자를 이스케이프하지 않아 lxml 이 구조를 잘못 복구한다.
# 실측(FY2024, 400 filing):
#     꺾쇠 안 텍스트('<당기말')      99.8%  → 추출 영향 없음
#     미이스케이프 '&'               91.8%  → 추출 영향 없음
#     ★속성값 안 따옴표              2.0%  → **치명적**
# 앞의 둘은 손상이 본문 텍스트에서 끝나지만, 속성 따옴표가 깨지면 태그 중첩이 무너져
# 그 뒤 내용이 통째로 사라진다. 성일하이텍 FY2024 는 이 때문에 추출 셀 1,143 밖에 안 나왔고
# 복구 후 3,407(주석 섹션 17→75)이 됐다. 오류 없이 조용히 손실되던 것이라 지금까지 안 보였다.
#
# 250 filing 검증: 파싱오류 15,720→238 · 고아TR 6,892→57 · 추출 셀 +0.32% ·
#   값이 바뀐 filing 5(2%). 바뀐 것은 전부 **오귀속 교정**이었다
#   (예: '차입금, 기준이자율' 이 '8. 관계기업투자' 밑 → '16. 차입금' 으로 이동).

# ★R224(2026-10-05) — 선언 안 된 명명 엔티티를 파싱 전에 없앤다.
# DART 원문은 서식 줄바꿈을 `&cr;` 로 쓴다(표본 348 filing 중 158개, 219,771회 — TD/TH/TE 셀
# 안에도 있음). XML 에 선언되지 않은 엔티티라 libxml2 가 recover 모드로 들어가는데, **그 뒤로는
# `&amp;`·`&lt;`·`&gt;`·`&quot;` 를 조용히 버린다**(`&#38;` 같은 숫자 참조는 유지):
#   <a>x&cr;y<b>S&amp;T</b></a> → 'ST'  (KR모터스 2018 '(주)S&TC' → '(주)STC', 'K&S WIRE' → 'KS WIRE')
# 원문의 실제 '&' 는 이스케이프 없이 맨 '&' 로 쓰이고(표본 3,954회), 명명 엔티티는 `&cr;` 와
# `&reg;`(1회)뿐이었다. 그래서 '&이름;' 꼴은 서식 기호로 보고:
#   · XML 기본 5종(amp lt gt quot apos) → 그대로
#   · cr → 삭제. libxml2 가 지금까지도 삭제해 왔다('x&cr;y' → 'xy') — 셀 문자열을 바꾸지
#     않으려고 같은 결과를 유지한다(줄바꿈 복원은 라벨이 바뀌는 별개 결정).
#   · HTML 명명 엔티티(reg 등) → 숫자 문자 참조('®')
#   · 그 밖의 '&xyz;' → 실제 문자열로 보고 '&amp;xyz;'
_XML_PREDEFINED = frozenset({b"amp", b"lt", b"gt", b"quot", b"apos"})
_DART_FORMAT_DROP = frozenset({b"cr"})
_NAMED_ENTITY = re.compile(rb"&([a-zA-Z][a-zA-Z0-9]{0,15});")


def _resolve_named_entity(m: "re.Match") -> bytes:
    name = m.group(1)
    if name in _XML_PREDEFINED:
        return m.group(0)
    if name in _DART_FORMAT_DROP:
        return b""
    cp = name2codepoint.get(name.decode("ascii"))
    if cp is not None:
        return b"&#%d;" % cp
    return b"&amp;" + name + b";"


# 엔티티가 아닌 '&'  (&amp; &#123; &#x1F; 는 보존)
_BAD_AMP = re.compile(
    rb"&(?!(?:[a-zA-Z][a-zA-Z0-9]{1,7}|#[0-9]{1,7}|#x[0-9a-fA-F]{1,6});)"
)
# 속성값 안의 이스케이프 안 된 따옴표:  ENG=""KB Kookmin Bank" VALIGN="MIDDLE"
# ★정상적인 빈 속성(ENG="" …)을 깨면 안 되므로, 따옴표 사이에 '=' '<' '>' 가 없고
#   닫는 따옴표 뒤가 공백/'>' 일 때만 적용한다.
_BAD_ATTR_QUOTE = re.compile(rb'=""([^"=<>]{1,120})"(?=[\s>])')
# ★ 위 규칙은 `=""값"` **한 형태**만 본다. 2026-08-05 전수 절단 스캔(102,123건)에서 나머지
#   형태들이 그대로 남아 **255건이 조용히 절단**되고 있었다(최악 NHN KCP 886표→98표).
#   실측 형태:
#     ENG="" Shinhan Securities Co., Ltd. ""        양끝 2개
#     ENG="Vietnam""                                 끝 2개
#     ENG="Medical … Laboratories ("GCML")"          중간
#   형태를 열거하는 대신 **구조**로 일반화한다 — 진짜 닫는 따옴표는 그 뒤가 '다음 속성'
#   이거나 '태그 끝'인 것뿐이고, 그 앞의 따옴표는 전부 값의 일부다.
#   값에 `<`/`>` 는 허용하지 않는다(태그 경계를 넘지 않기 위한 안전선).
_ATTR_VALUE_RE = re.compile(
    rb'(\s[A-Za-z][A-Za-z0-9_.:-]*\s*=\s*)"([^<>]*?)"'
    rb'(?=\s+[A-Za-z][A-Za-z0-9_.:-]*\s*=|\s*/?>)'
)


def _escape_attr_quotes(m: "re.Match") -> bytes:
    """속성값 안에 남은 날 따옴표만 `&quot;` 로. 없으면 원문 그대로(불필요한 재작성 방지)."""
    name, val = m.group(1), m.group(2)
    if b'"' not in val:
        return m.group(0)
    return name + b'"' + val.replace(b'"', b"&quot;") + b'"'
# DART 실제 태그(실측 60 filing 에서 lxml 이 만든 '태그' 282종 중 진짜는 아래 40여 종뿐,
# 나머지는 '<당기말>' '<파묘>' 같은 본문 텍스트였다). 화이트리스트 밖이면 텍스트로 본다.
_DART_TAGS = (
    "DOCUMENT DOCUMENT-NAME COMPANY-NAME FORMULA-VERSION COVER COVER-TITLE BODY "
    "LIBRARY SUMMARY SECTION-1 SECTION-2 SECTION-3 TITLE P SPAN TABLE TABLE-GROUP "
    "THEAD TBODY TR TD TH TE TU COL COLGROUP IMAGE IMG IMG-CAPTION PGBRK CORRECTION "
    "EXTRACTION A BIG E FLY KNIGHTS MPN SHU THE WESTERN"
).split()
# ★ `<?` / `<!` 를 무조건 예외로 두면 안 된다(2026-08-05). 종전에는 `|[!?]` 로 통째 면제해,
#   본문에 나온 '<?틴 블레이크의 걸작선>'(책 제목 — 제출사가 이 하나만 이스케이프를 빠뜨렸다)이
#   **처리명령(PI)의 시작**으로 해석됐다. `?>` 가 없으니 PI 가 끝나지 않아 **그 지점부터 파일
#   끝까지 통째로 삼켜졌다** — 웅진 20190401004194 는 문서의 5.9% 에서 파싱이 죽어 원문 929표
#   중 101표만 남았다(오류 없이 조용히). 웅진 계열 19건이 같은 형태다.
#   lxml 은 이걸 recover 로 못 살린다: 마지막 에러가 'ParsePI: PI 틴 never end' 하나뿐이고
#   그 앞은 정상 파싱된 것처럼 보인다.
#
#   실측(무작위 497 filing): `<?` 는 **XML 선언 `<?xml` 뿐**이고 `<!` 는 **0건**이다
#   (주석·CDATA·DOCTYPE 을 쓰지 않는다). 그래서 예외를 그 둘로 좁혀도 잃는 것이 없다.
_BAD_LT = re.compile(
    rb"<(?!/?(?:" + b"|".join(t.encode() for t in sorted(_DART_TAGS, key=len, reverse=True))
    + rb")(?![A-Za-z0-9-])"
    rb"|\?xml[\s?]"                       # XML 선언만 PI 로 인정
    rb"|!--|!\[CDATA\[|!DOCTYPE)",        # 마크업 선언(실측 0건이나 방어적으로 유지)
    re.IGNORECASE,
)


# ★R246 — `&cr;` between two stacked amounts of one cell is a line break, not nothing.
# `<TD>20,929,364&cr;90,128,006</TD>` read as '20,929,36490,128,006' (one fake amount). A break
# right after a thousands group (`,ddd`) and before another amount token becomes a newline
# character, so the cell keeps its two printed numbers. Anything else (`2,003&cr;3차`, `193&cr;87`)
# keeps the R224 deletion.
# R258 - blank lines may sit between the stacked amounts (`53,040,262,118&cr;&cr;43,714,275,259`, 코리안리
# 20180515001565; `1,012,264&cr;&cr;&cr;821,771`, 대신증권 20150817000902): any number of extra `&cr;`
# before the next amount token still marks a break (the extras are deleted by R224 afterwards).
# R296-b - a cell whose FIRST line is a lone dash (`<TD>-&cr;3,272,017</TD>`, 성우테크론 20150515000581 table 227:
# the dash is the empty placeholder of the first stacked line) breaks after the dash too; read glued it became
# the negative number -3,272,017 although every other cell of the column adds up to +3,272,017.
_AMOUNT_STACK_BREAK = re.compile(rb"(?<=,\d{3})&cr;(?=(?:&cr;)*(?:\d{1,3}(?:,\d{3})*|\(\d{1,3}(?:,\d{3})+\)|-)(?:&cr;|<|\s|$))"
                                   rb"|(?<=&cr;-)&cr;(?=\d{1,3}(?:,\d{3})*(?:&cr;|<|\s|$))")
_R296B_DASH_FIRST_LINE = True
# R496 - the same break when the amount is wrapped in its own tag (`<SPAN>13,151,450</SPAN>&cr;238,565,644`, 동방아그로
# 20140530000504 table 51, or `13,151,450&cr;<SPAN>238,565,644</SPAN>`): R246 sees the tag between the group and `&cr;`, so
# R224 glued the two printed numbers into '13,151,450238,565,644'. Only SPAN / P wrappers are looked through.
_R496_WRAPPED_AMOUNT_BREAK = True
_R496_NEXT = rb"(?:\d{1,3}(?:,\d{3})*|\(\d{1,3}(?:,\d{3})+\)|-)(?:&cr;|&#10;|<|\s|$)"   # &#10;: R246 ran first
_R496_OPEN = rb"<(?:SPAN|P)\b[^<>]*>"
# like R246, nothing may stand between '&cr;' and the next token: a printed line break there already separates them
_R496_CLOSED_BEFORE = re.compile(rb"(,\d{3}(?:</(?:SPAN|P)>)+)&cr;(?=(?:&cr;)*(?:" + _R496_OPEN + rb")*" + _R496_NEXT + rb")")
_R496_OPENED_AFTER = re.compile(rb"(,\d{3})&cr;(?=(?:&cr;)*(?:" + _R496_OPEN + rb")+" + _R496_NEXT + rb")")
# R413- a cell that prints the SAME small integer on two lines (`90&cr;90`, 신원종합개발 20170515003358
# table 149: the day count of a treasury-share row, printed once per line) keeps its line break. R224 deletes
# `&cr;`, which glued the two lines into `9090`, a value printed nowhere. With the break kept the cell has two
# numbers, so parse_amount's guard reads it as no number and the raw text stays in value_raw (R6).
# Only the identical pair is handled: a differing pair (`44&cr;6`) may be one number split across lines (R202).
_R413_IDENTICAL_LINES_BREAK = re.compile(rb">(\s*)(\d{1,3})&cr;(?=\2\s*<)")
_R413_IDENTICAL_LINES = True
# R506 - a short line (`21`, `1,3023`) followed by `&cr;` and a comma-grouped amount: R246 only breaks after a `,ddd`
# group, so `21&cr;25,231` was read '2125,231' (바이오톡스텍 20181114001945) and `1,3023&cr;17,960,000` was read
# '1,302317,960,000' (동방아그로 20170814000698). The break is kept when either
#   (a) gluing the two lines would give no validly grouped number, or
#   (b) the line above the short one is itself a comma-grouped amount: the cell is already a stack of amounts
#       (`1,193,755&cr;21&cr;7,535` was read '1,193,755 / 217,535', 바이오톡스텍 20190401002896).
# Otherwise a number wrapped inside its digits (`2&cr;5,231` -> '25,231') stays one number.
_R506_SHORT_LINE_BREAK = True
_R506_LINE_PAIR = re.compile(rb"(,\d{3}\)?[ \t]*(?:&cr;|&#10;)+[ \t\r\n]*|(?:>|&cr;|&#10;)[ \t\r\n]*)"
                             rb"(\d[\d,]*)([ \t]*)&cr;"
                             rb"(?=[ \t\r\n]*(\d{1,3}(?:,\d{3})+)(?:&cr;|&#10;|<|\s|$))")
_GROUPED_NUMBER = re.compile(rb"\d{1,3}(?:,\d{3})+")


def _break_short_line_amount(raw: bytes) -> bytes:
    def fix(m):
        head, token, tail, amount = m.group(1, 2, 3, 4)
        stacked = head.startswith(b",")
        if token.endswith(b",") or _GROUPED_NUMBER.fullmatch(token):    # a whole amount is not a short line
            return m.group(0)
        if not stacked and _GROUPED_NUMBER.fullmatch(token + amount):
            return m.group(0)
        return head + token + tail + b"&#10;"

    return _R506_LINE_PAIR.sub(fix, raw)


# R532 - one printed amount of a note cell split over SPANs at a thousands comma (`<SPAN>7,359</SPAN>\n<SPAN>,390</SPAN>`,
# `<SPAN>9,845,</SPAN>\n<SPAN>549</SPAN>`, 동방아그로 20150817000446 separate table 51). The whitespace of the XML source between the
# two tags was read as a line break, so a stacked cell printed '7,359 / ,390 / 171,494,200' and its first line was taken for the
# amount 7,359. Only one of the two pieces may be tagged (`1,393\n<SPAN>,105,320</SPAN>USD`, 20241114000702 table 115). The line break
# (and a closing + opening tag pair) inside the number is removed; digits are untouched. The whole run of pieces is judged at once
# (`2|5,|145`): joined it must be one grouped number, and at least one split must touch a comma - two whole amounts never join.
_R532_SPAN_SPLIT_AMOUNT = True
_R532_OPEN = rb"<SPAN\b[^<>]*(?<!/)>"
_R532_GAP = rb"(?:</SPAN>\s*" + _R532_OPEN + rb"|</SPAN>[ \t\r]*\n\s*|[ \t\r]*\n\s*" + _R532_OPEN + rb")"
_R532_ANY = re.compile(rb"," + _R532_GAP + rb"\d|" + _R532_GAP + rb",")        # cheap test: most files have no such split
_R532_RUN = re.compile(rb"(?<![\d,.])\d[\d,]*(?:" + _R532_GAP + rb"[\d,]+)+(?![\d.])")
_R532_GAP_RE = re.compile(_R532_GAP)
_ANY_TAG = re.compile(rb"<[^<>]*>")
_R532_ONE_NUMBER = re.compile(rb"\(?-?\d{1,3}(?:,\d{3})+\)?")
_R532_TAG_PAIR = re.compile(rb"</SPAN>\s*" + _R532_OPEN)


def _r532_close_gap(m) -> bytes:
    """A closing + opening tag pair goes away; a single tag stays (the markup must stay balanced), only the break goes."""
    return b"" if _R532_TAG_PAIR.fullmatch(m.group(0)) else m.group(0).strip()


def _join_span_split_amount(raw: bytes) -> bytes:
    """R532 applies to the table cells of the notes only, like R296 / R427 / R525."""
    if not _R532_ANY.search(raw):
        return raw
    starts, notes = _note_section_starts(raw)
    if not any(notes):
        return raw

    def run(m):
        joined = _R532_GAP_RE.sub(b"", m.group(0))
        if not (_R532_ANY.search(m.group(0)) and _GROUPED_NUMBER.fullmatch(joined)):
            return m.group(0)
        return _R532_GAP_RE.sub(_r532_close_gap, m.group(0))

    def cell(m):
        i = bisect.bisect_right(starts, m.start()) - 1
        if i < 0 or not notes[i] or b"</SPAN>" not in m.group(2):
            return m.group(0)
        out = _R532_RUN.sub(run, m.group(0))
        # a cell that prints ONE number is read from all its pieces (R442, 3+ of them); joining only some of the pieces ('2', two
        # empty SPANs, '0,' + '000': 20140829001008) would leave '2 / 0,000', which no reader takes - such a cell stays as it is
        pieces = _ANY_TAG.sub(b"", out).split()
        return m.group(0) if len(pieces) > 1 and _R532_ONE_NUMBER.fullmatch(b"".join(pieces)) else out

    return _CELL_BLOCK.sub(cell, raw)


_DASH_FIRST_LINE_BREAK = re.compile(rb"(?<=>-)&cr;(?=\d{1,3}(?:,\d{3})+(?:&cr;|<|\s|$))")
# R301 - the same for dash lines followed by blanks or repeated (`- &cr;- &cr;1,473,000,000`, 피제이전자
# 20150813000809 table 13): every lone dash line breaks, so the cell is no negative amount either
_R301_DASH_LINES = True
_DASH_LINES_BREAK = re.compile(rb"(>\s*(?:-\s*&cr;\s*)+)(?=\d{1,3}(?:,\d{3})+(?:&cr;|<|\s|$))")
# R525 - what R296-b / R301 still let through as a negative number: a blank line above the dash or below it
# (`&cr;-&cr; 154,353`, 성우전자 20161114001949 table 42) and several dash lines without a space (`-&cr;-&cr;72,070,290`: R246
# already turned the last `&cr;` into a newline, so R301 no longer matched). Every line break between the dash lines and the
# comma-grouped amount is kept; a dash and an amount on ONE line (`- 1,234`) stay a negative number. A number without a
# thousands group (`-&cr;327`) keeps its old reading, as R296-b decided. Notes only (`_break_note_dash_lines`).
_R525_DASH_BLANK_LINES = True
_R525_BR = rb"(?:&cr;|&#10;)"
_R525_DASH_LINES_BREAK = re.compile(rb"(>\s*(?:" + _R525_BR + rb"\s*)*(?:-\s*(?:" + _R525_BR + rb"\s*)+)+)"
                                    rb"(?=\d{1,3}(?:,\d{3})+(?:&cr;|&#10;|<|\s|$))")
# R534 - the minus sign and its digits on ONE printed line, parted by a blank (or empty) SPAN
# (`<TD>-\n<SPAN>        </SPAN>63,424\n</TD>`, 윤성에프앤씨 20240814001759 table 60). The newline belongs to the XML source, not to the
# print (a printed line break is `&cr;` or a new <P>), yet R296-b took it for 'dash line, amount line' and left the cell without
# a value. Only the source newline goes; the cell reads '-        63,424', a negative number as before R296-b. Notes only.
_R534_SOURCE_NEWLINE_AFTER_MINUS = True
_R534_MINUS_BLANK_SPAN = re.compile(rb"(<T[DEUH]\b[^<>]*>\s*-)[ \t\r]*\n\s*(<SPAN\b[^<>]*(?<!/)>[ \t]*</SPAN>)\s*"
                                    rb"(?=\d{1,3}(?:,\d{3})*\s*</T[DEUH]>)")


# R274 - a row whose label cell prints several lines (`주당이익&cr;   기본주당순이익&cr;   희석주당순이익`)
# prints one amount per line in its other cells (`172&cr;170`); limited to per-share rows (`주당`). R246 only breaks after a `,ddd` group, so
# small integers fused into `172170`. In such a row a `&cr;` between two digit runs is a line break.
_R274_STACKED_ROW_DIGIT_BREAK = True
_TR_BLOCK = re.compile(rb"<TR\b[^>]*>.*?</TR>", re.DOTALL)
_FIRST_TD = re.compile(rb"<TD\b[^>]*>(.*?)</TD>", re.DOTALL)
_PER_SHARE_KEYS = ("주당".encode(), "주당".encode("cp949"))
_DIGIT_CR_DIGIT = re.compile(rb"(?<=\d)&cr;(?=\d)")


def _break_stacked_row_digits(raw: bytes) -> bytes:
    if b"&cr;" not in raw:
        return raw

    def fix(m):
        tr = m.group(0)
        first = _FIRST_TD.search(tr)
        if not first or first.group(1).count(b"&cr;") < 2 or not any(k in first.group(1) for k in _PER_SHARE_KEYS):
            return tr
        head, tail = tr[:first.end()], tr[first.end():]
        return head + _DIGIT_CR_DIGIT.sub(b"&#10;", tail)

    return _TR_BLOCK.sub(fix, raw)


# R296 - a row that packs several logical rows into its cells ('수익&cr;금융수익&cr;기타이익&cr;소계&cr;...' in
# the label cell, one printed value per line in each value cell, empty lines kept: 삼영이엔씨
# 20171129000152 separate table 21). The reader deletes `&cr;`, which glued the lines of every cell
# together and lost the empty lines, so neither the label nor the values could be paired by line.
# Only when the label cell has 3+ lines and EVERY other cell that prints something has exactly the same
# number of lines (empty lines count), each `&cr;` of that row becomes the marker character U+E001
# (a numeric reference: the files may be EUC-KR). report_lines splits such a row line by line.
_R296_STACKED_ROWS = True
_CELL_BLOCK = re.compile(rb"<(TD|TH)\b[^>]*>(.*?)</\1>", re.DOTALL)
_R296_MARK = b"&#57345;"
# R304 - the same for a row of exactly two lines (see _mark_stacked_rows); the downstream split is
# report_lines._stacked_subrows.
_R304_TWO_LINES = True
# R296-c - a row whose label cell is ONE line but whose last cells are stacked: a name cell ('기초자산 가격&cr;기초자산
# 변동성&cr;무위험이자율') followed by value cells of the same line count ('21,514원&cr;56.12%&cr;1.47%'), 파생상품부채
# 평가표 (20200330004599 table 36). Only those cells' line breaks are marked; the other cells keep their text.
_R296C_STACKED_VALUE_CELLS = True
_R296C_MIN_LINES = 3
_R296C_MAX_LINE_LEN = 40
def _r296c_value_line_re() -> re.Pattern:
    alts = []
    for enc in ("utf-8", "cp949"):
        units = "|".join(re.escape(u) for u in ("%", "%p", "원", "천원", "백만원", "회", "주", "좌", "배", "년", "개월", "일", "개", "명", "건"))
        alts.append(("[\\(\\[]?-?[\\d,]+(?:\\.\\d+)?[\\)\\]]?\\s*(?:" + units + ")?").encode(enc))
        alts.append(("연\\s*[\\d.]+\\s*%").encode(enc))             # '연 9%'
    return re.compile(b"|".join(alts))


_R296C_VALUE_LINE = _r296c_value_line_re()
_R304_AMOUNT_LINE = re.compile(rb"\(?-?[\d,]+(?:\.\d+)?\)?")
_R304_VALUE_LINE = re.compile(rb"|-|\(?-?[\d,]+(?:\.\d+)?\)?")


_SECTION_TITLE = re.compile(rb"<SECTION-([12])\b[^>]*>\s*<TITLE[^>]*>(.*?)</TITLE>", re.DOTALL)
_NOTE_WORDS = ("주석".encode("utf-8"), "주석".encode("cp949"))


# R432 (2026-12-18): legacy (2014) filings print the notes inside 'XI. 재무제표 등' with NO note section title; the
# only marker is a bold paragraph that holds nothing but '2. 연결 재무제표에 대한 주석' / '3. 재무제표에 대한 주석'.
# Without a note region R296/R304/R427 (stacked cells) never applied there (플레이위드 20140527000071 table 28).
_R432_LEGACY_NOTE_HEADING = True


def _legacy_note_heading_re() -> re.Pattern:
    # '2. 연결 재무제표에 대한 주석', '가. 연결재무제표에 대한 주석', '재무제표에 대한 주석', '나. 연결재무제표 주석'
    # (a <P> or <SPAN> that holds nothing else)
    alts = []
    for enc in ("utf-8", "cp949"):
        mid = "(?:(?:\\d{1,2}|가|나|다|라|마)\\.\\s*)?(?:연결|별도|개별)?\\s*재무제표(?:에\\s*대한)?\\s*주석".encode(enc)
        # R432-b: the heading may be printed inside angle brackets ('<연결재무제표에 대한 주석>', 프리엠스 20140515000436)
        alts.append(rb"<(?:P|SPAN)\b[^>]*>\s*(?:<|&lt;)?\s*" + mid + rb"\s*(?:>|&gt;)?\s*(?:&cr;|\s)*</(?:P|SPAN)>")
    return re.compile(b"|".join(alts), re.DOTALL)


_LEGACY_NOTE_HEADING = _legacy_note_heading_re()

# R432-c (2026-12-24): the legacy layout (R416 reads its note zones at the element level) has note zones that R432's one printed
# heading form does not catch: (a) a short marker line with a symbol/enumerator or '관한' ('▣연결재무제표 주석', '1. 당반기 연결재무제표 주석',
# 'Ⅰ. 연결재무제표에 관한 주석'), (b) NO marker at all (R416-c): the notes follow the statements directly and open with a numbered
# heading ('1. 일반사항', '2. 유의적인 회계정책'). The byte-level region (until the next section element, like R432) is opened by (a) the marker
# line, or (b) the first '1. …' heading printed after the first 현금흐름표 title cell.
_R432C_LEGACY_ZONES = True


def _r432c_res():
    marker, opener, stmt = [], [], []
    for enc in ("utf-8", "cp949"):
        sym = "(?:(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\\.|\\d+[.)]|\\([0-9가-하]\\)|[가-하][.)]|[▣■□◆◇●○◎▶▷※★☆])\\s*)*"
        mid = sym + "(?:당반기|당분기|당기|당)?\\s*(?:연결|별도|개별)?\\s*재무제표(?:\\s*등)?\\s*(?:에\\s*대한|의\\s*대한|에\\s*관한|의)?\\s*주석(?:\\s*사항)?(?:\\s*등)?(?:\\s*-\\s*계속)?"
        marker.append((rb"<(?:P|SPAN)\b[^>]*>\s*(?:<|&lt;|\[)?\s*" + mid.encode(enc) + rb"\s*(?:>|&gt;|\])?\s*(?:&cr;|\s)*</(?:P|SPAN)>"))
        opener.append(rb"<(?:P|SPAN)\b[^>]*>(?:\s|&cr;|<SPAN\b[^>]*>)*1\s*(?:\.|" + "．".encode(enc) + rb")\s*[^\s<&\d]")
        stmt.append(rb">\s*(?:<SPAN[^>]*>\s*)?" + "(?:연결\\s*)?현금흐름표".encode(enc) + rb"\s*<")
    return (re.compile(b"|".join(marker), re.DOTALL), re.compile(b"|".join(opener), re.DOTALL),
            re.compile(b"|".join(stmt), re.DOTALL))


_R432C_MARKER, _R432C_OPENER, _R432C_STMT = _r432c_res()

# R432-d (2026-12-29): R432-c looked for '1. …' anywhere after the cash flow title, also past the end of 'XI. 재무제표 등'. 우진플라임
# 20140530000185 has no '1. …' paragraph there, so the region opened in 'XII. 부속명세서' and no note table was inside it. The opener is
# searched only up to the next section element and may carry any note number 1..10, like the element-level reader (R416-c2).
_R432D_OPENER_IN_SECTION = True
_R432D_OPENER = re.compile(_R432C_OPENER.pattern.replace(rb"*1\s*(?:", rb"*(?:10|[1-9])\s*(?:"), re.DOTALL)


def _note_section_starts(raw: bytes) -> tuple[list[int], list[bool]]:
    """Start offsets of the SECTION-1/2 elements and whether each is a note section (title has '주석').
    R432: when no section title says '주석', a paragraph holding only '… 재무제표에 대한 주석' opens a note region
    that lasts until the next section element."""
    pos, is_note = [], []
    for m in _SECTION_TITLE.finditer(raw):
        pos.append(m.start())
        is_note.append(any(w in m.group(2) for w in _NOTE_WORDS))
    if _R432_LEGACY_NOTE_HEADING and not any(is_note):
        extra = [m.start() for m in _LEGACY_NOTE_HEADING.finditer(raw)]
        if _R432C_LEGACY_ZONES and not extra:
            extra = [m.start() for m in _R432C_MARKER.finditer(raw)]
            if not extra:
                sm = _R432C_STMT.search(raw)
                if _R432D_OPENER_IN_SECTION:
                    # R432-d: the notes follow the statements inside the SAME section
                    end = next((p0 for p0 in pos if sm and p0 > sm.end()), len(raw))
                    om = _R432D_OPENER.search(raw, sm.end(), end) if sm else None
                else:
                    om = _R432C_OPENER.search(raw, sm.end()) if sm else None
                extra = [om.start()] if om else []
        if extra:
            merged = sorted([(p0, n0) for p0, n0 in zip(pos, is_note)] + [(x, True) for x in extra])
            pos, is_note = [a for a, _ in merged], [b for _, b in merged]
    return pos, is_note


# R432-b: a cell holding markup is not split; a printed angle-bracket word ('<상장주식>(주1)', '<수익증권>') is text, not markup
_R432B_PRINTED_ANGLE_TEXT = True
_NESTED_TAG = re.compile(rb"<(?![\x80-\xff])" if _R432B_PRINTED_ANGLE_TEXT else rb"<")   # '<' followed by a non-ASCII byte (Korean word) is text
# R296-d: a plain <SPAN>...</SPAN> wrapper around the cell text is no nested markup for the stacked-row test (one
#   wrapped cell used to keep the whole row from being split by line, e.g. 20180330000152 table 54).
_R296D_PLAIN_SPAN = True
_NESTED_TAG_NO_SPAN = re.compile(rb"<(?!/?SPAN\b)(?![\x80-\xff])" if _R432B_PRINTED_ANGLE_TEXT else rb"<(?!/?SPAN\b)")


# R478 (2026-12-29): the first cell of an R296-c row may itself be wrapped over fewer lines than the stack ('제23기&cr;1분기' next to
# '매출채권&cr;미수금&cr;선급금&cr;장기성매출채권&cr;보증금' | '776&cr;6&cr;1&cr;231&cr;10', 우진플라임 20140530000185 table 129). R296-c asked
# for a ONE-line first cell, so the row was left alone and R224 glued the lines into 7,766,123,110.
_R478_WRAPPED_FIRST_CELL = True
# R493 (2026-12-30): a summary row stacked over 3+ lines ('환산이익&cr;환산손실&cr;...' | '-' | '-' | '174,471&cr;(9,098)&cr;-&cr;(24,280)',
# SYTS 20200330004179) was left alone because a cell holding one dash did not carry k lines; only the first amount was read.
_R493_LONE_DASH_TALL_STACK = True


def _is_wrapped_first_cell(cells: list, k: int) -> bool:
    """R478: every non-empty line of the first cell is text (no amount) and the row has a taller stack to its right."""
    lines = [x.strip() for x in cells[0].split(b"&cr;")]
    return (k > 1 and any(lines) and not any(x and _R304_AMOUNT_LINE.fullmatch(x) for x in lines)
            and max(c.count(b"&cr;") + 1 for c in cells[1:]) > k)


def _mark_stacked_value_cells(tr: bytes, cells: list) -> bytes:
    """R296-c: one-line label cell, then 2+ cells of the same line count m >= 3 (the first one a name cell without
    any amount line, every other one printing a digit, each line short). Marks the line breaks of those cells only."""
    counts = [c.count(b"&cr;") + 1 for c in cells]
    top = max(counts)
    idx = [i for i, n in enumerate(counts) if n == top]          # a shorter stacked cell (a wrapped 2-line text) is left as it is
    if len(idx) < 2 or top < _R296C_MIN_LINES or idx[0] == 0:
        return tr
    names = [x.strip() for x in cells[idx[0]].split(b"&cr;")]
    if any(not x or re.search(rb"\d", x) and _R304_AMOUNT_LINE.fullmatch(x) for x in names):
        return tr
    for i in idx[1:]:
        lines = [x.strip() for x in cells[i].split(b"&cr;")]
        if any(len(x) > _R296C_MAX_LINE_LEN for x in lines):
            return tr
        # a value line is empty, a dash or a bare number (with %, a unit word) - a header word with a digit ('제1039호에 따른') is not
        vals = [x for x in lines if x and x != b"-"]
        if not vals or any(not _R296C_VALUE_LINE.fullmatch(x) for x in vals):
            return tr
    if any(len(x) > _R296C_MAX_LINE_LEN for x in names):
        return tr
    out = tr
    for i in idx:
        out = out.replace(cells[i], cells[i].replace(b"&cr;", _R296_MARK), 1)
    return out


# R509 (2027-01-01): a label cell and ONE amount cell stacked over the same 3+ lines ('토지&cr;건물&cr;기계장치' |
# '5,441,730&cr;2,763,746&cr;9,822,103') whose neighbours print one merged value for the whole group or a wrapped
# remark ('대구,산업,농협,&cr;국민,신한은행') were left glued because R296 asks the same line count of every cell
# (경창산업 20150817000563 table 53, 폴라리스세원 20190530000440 table 41). Only the label and that amount cell are
# marked; report_lines keeps the other cells on one base row.
_R509_ONE_AMOUNT_COLUMN = True
_R509_GROUPED_LINE = re.compile(rb"\(?-?\d{1,3}(?:,\d{3})+\)?")


def _mark_one_amount_column(tr: bytes, cells: list, k: int) -> bytes:
    """R509: exactly one cell prints k lines that are all grouped amounts; no other cell prints two amount lines or
    a k-line stack with digits (a second column whose line pairing is unknown)."""
    if not _R509_ONE_AMOUNT_COLUMN or k < 3:
        return tr
    names = [x.strip() for x in cells[0].split(b"&cr;")]
    # a line that opens with '(' goes on from the line above: one name wrapped, not a list (선진 20150813000434
    # '서울시 강동구 둔촌동&cr;517-3 토지, 건물&cr;(유형자산/투자부동산)' beside three loan amounts)
    if any(not x or x.startswith(b"(") or _R304_AMOUNT_LINE.fullmatch(x) for x in names):
        return tr
    part = []
    for i in range(1, len(cells)):
        lines = [x.strip() for x in cells[i].split(b"&cr;")]
        if len(lines) == k and all(_R509_GROUPED_LINE.fullmatch(x) for x in lines):   # every line an amount
            part.append(i)
            continue
        if sum(1 for x in lines if re.search(rb"\d", x) and _R304_AMOUNT_LINE.fullmatch(x)) > 1:
            return tr
        if len(lines) == k and re.search(rb"\d", cells[i]):
            return tr
    if len(part) != 1:
        return tr
    out = tr
    for i in (0, part[0]):
        out = out.replace(cells[i], cells[i].replace(b"&cr;", _R296_MARK), 1)
    return out


# R296-e (2027-01-01): R296-c skipped a row whose cells are each wrapped in ONE plain <P>...</P> (KBG 20211111000029
# table 10: the name cell and the value cell '1.88%&cr;6.90%&cr;27.15%&cr;10,600' stayed glued). Only the one-line-label
# path (R296-c) looks through that wrapper; a cell with two paragraphs or any other tag is still markup.
_R296E_PLAIN_P = True
_R296E_P_WRAPPER = re.compile(rb"\s*<P\b[^>]*(?<!/)>(.*)</P>\s*", re.DOTALL)


def _unwrap_plain_p(cell: bytes) -> bytes:
    m = _R296E_P_WRAPPER.fullmatch(cell)
    if not m or re.search(rb"</?P\b", m.group(1)):
        return cell
    return m.group(1)


# R511 (2027-01-01): a total row whose name is vertically centred by blank lines ('&cr;합 계&cr;') beside one cell
# that prints the total per currency ('3,600,000&cr;USD 36,960,232.00&cr;CNY 199,100,000.00', 오스템 20210322000776
# table 171) is one row, not three: R296 gave the won total to the blank first label line and dropped it. Such a row is
# left unsplit, so the cell is read like any 'amount + currency tail' cell (R294).
_R511_CENTRED_NAME_CURRENCY_STACK = True
_R511_FX_LINE = re.compile(rb"[A-Z]{3}[ \t]*\(?-?[\d,]+(?:\.\d+)?\)?")


def _is_centred_name_currency_stack(cells: list) -> bool:
    """R511: the name cell prints one text line, not the first one; every other cell that prints something is
    'won amount or dash' followed only by '<currency code> <amount>', dash or empty lines."""
    names = [x.strip() for x in cells[0].split(b"&cr;")]
    if names[0] or sum(1 for x in names if x) != 1:
        return False
    won = fx = False
    for c in cells[1:]:
        lines = [re.sub(rb"<[^>]*>", b"", x).strip() for x in c.split(b"&cr;")]
        if not any(lines):
            continue
        head, tail = lines[0], lines[1:]
        if head and head != b"-" and not _R509_GROUPED_LINE.fullmatch(head):
            return False
        if any(x and x != b"-" and not _R511_FX_LINE.fullmatch(x) for x in tail):
            return False
        won = won or bool(_R509_GROUPED_LINE.fullmatch(head))
        fx = fx or any(_R511_FX_LINE.fullmatch(x) for x in tail)
    return won and fx


# R527 (2027-01-01): a two-line row ('보통주&cr;우선주' | '112,582,792주&cr;3,837,847주(*)' | '281,457&cr;9,595' | '44%&cr;44%',
# S-Oil 20160330004075 table 122) was left glued because R304 takes bare numbers only. As the first data row it was then read
# as table header and vanished. A cell may print a unit word / % / footnote mark when BOTH its lines carry the same unit
# ('1,234&cr;(12%)' is one value with its rate, no second row) and another cell of the row prints two bare grouped amounts.
_R527_UNIT_LINES = True
_SPAN_TAG = re.compile(rb"</?SPAN\b[^>]*>")


def _r527_unit_line_res() -> tuple:
    out = []
    for enc in ("utf-8", "cp949"):
        out.append(re.compile(rb"\(?-?[\d,]+(?:\.\d+)?\)?\s*(" + "주|좌|원|%".encode(enc) + rb")?\s*(?:\((?:\*+\s*\d{0,2}|"
                              + "주".encode(enc) + rb"\s*\d{1,2})\))?"))
    return tuple(out)


_R527_UNIT_LINE = _r527_unit_line_res()


def _is_same_unit_pair(cell: bytes) -> bool:
    """R527: both lines of the cell are a number with the same unit word (or dash / empty). SPAN wrappers are no markup
    here, as in R296-d ('<SPAN>123,841&cr;</SPAN> <SPAN>4,222</SPAN>', 20151116001376 table 52)."""
    lines = [x.strip() for x in _SPAN_TAG.sub(b"", cell).split(b"&cr;")]
    for rx in _R527_UNIT_LINE:
        found = [rx.fullmatch(x) for x in lines if x and x != b"-"]
        if found and all(found) and len({m.group(1) for m in found}) == 1:
            return True
    return False


def _has_two_grouped_amounts(cells: list) -> bool:
    return any(all(_R509_GROUPED_LINE.fullmatch(x.strip()) for x in c.split(b"&cr;")) for c in cells if b"&cr;" in c)


def _mark_stacked_rows(raw: bytes) -> bytes:
    """R296 applies to the notes only: the body statements (BS/IS/CF) read the same rows through their
    own path (R246/R258/R274), which must keep seeing the old cell text (코리안리 20180515001565 IS)."""
    if b"&cr;" not in raw:
        return raw
    starts, notes = _note_section_starts(raw)
    if not any(notes):
        return raw

    def fix(m):
        tr = m.group(0)
        i = bisect.bisect_right(starts, m.start()) - 1
        if i < 0 or not notes[i]:
            return tr
        if tr.count(b"&cr;") < (2 if _R304_TWO_LINES else 4) or tr.count(b"<TR") != 1:
            return tr
        cells = [(c.group(2)) for c in _CELL_BLOCK.finditer(tr)]
        nested = _NESTED_TAG_NO_SPAN if _R296D_PLAIN_SPAN else _NESTED_TAG
        if len(cells) < 2:
            return tr
        if _R511_CENTRED_NAME_CURRENCY_STACK and _is_centred_name_currency_stack(cells):
            return tr
        if any(nested.search(c) for c in cells):
            if _R296E_PLAIN_P and _R296C_STACKED_VALUE_CELLS:
                inner = [_unwrap_plain_p(c) for c in cells]
                if inner[0].count(b"&cr;") == 0 and not any(nested.search(c) for c in inner):
                    marked = _mark_stacked_value_cells(tr, inner)
                    if marked != tr:
                        return marked
            # R509: markup only in a neighbour cell ('<P>262,000,000</P><P>JPY 450,000,000</P>') does not stop the
            # one-column split, as long as that cell stacks no second bare amount
            if any(nested.search(c) and (i == 0 or b"&cr;" in c or sum(
                    1 for p in re.split(rb"<[^>]*>", c) if _R509_GROUPED_LINE.fullmatch(p.strip())) > 1)
                   for i, c in enumerate(cells)):
                return tr
            return _mark_one_amount_column(tr, cells, cells[0].count(b"&cr;") + 1)
        k = cells[0].count(b"&cr;") + 1
        if k == 1 and _R296C_STACKED_VALUE_CELLS:
            return _mark_stacked_value_cells(tr, cells)
        if _R478_WRAPPED_FIRST_CELL and _R296C_STACKED_VALUE_CELLS and _is_wrapped_first_cell(cells, k):
            return _mark_stacked_value_cells(tr, cells)
        if k <(2 if _R304_TWO_LINES else 3) or not cells[0].replace(b"&cr;", b"").strip():
            return tr
        if k == 2:
            # R304: a two-line row is split only when it is plainly two logical rows: both label lines print
            # text (no amount), and every value cell prints two lines that are amounts, dashes or empty
            if any(not x.strip() or _R304_AMOUNT_LINE.fullmatch(x.strip()) for x in cells[0].split(b"&cr;")):
                return tr
            # a second label line in brackets qualifies the first one (R304); its unit cells stay as they were
            units_ok = (_R527_UNIT_LINES and not cells[0].split(b"&cr;")[1].strip().startswith(b"(")
                        and _has_two_grouped_amounts([_SPAN_TAG.sub(b"", c) for c in cells[1:]]))
            for c in cells[1:]:
                if c.strip() != b"-" and c.replace(b"&cr;", b"").strip() and not all(
                        _R304_VALUE_LINE.fullmatch(x.strip()) for x in c.split(b"&cr;")):
                    if units_ok and c.count(b"&cr;") == 1 and _is_same_unit_pair(c):
                        continue                           # R527
                    return tr
        printed = 0
        for c in cells[1:]:
            if not c.replace(b"&cr;", b"").strip():
                continue                                   # a cell that prints nothing
            if (k == 2 or _R493_LONE_DASH_TALL_STACK) and c.strip() == b"-":
                continue                                   # R304 / R493: a lone dash prints no amount on any line
            if c.count(b"&cr;") + 1 != k:
                return _mark_one_amount_column(tr, cells, k)     # R509
            printed += 1 if re.search(rb"\d", c) else 0
        return tr.replace(b"&cr;", _R296_MARK) if printed else tr

    return _TR_BLOCK.sub(fix, raw)


# R427 (2026-12-17, user decision A): a note cell whose FIRST line is a comma-grouped amount and whose later lines
# print another amount ('3,600,000 &cr;(중소기업진흥공단, 선순위)&cr;13,400,000&cr;(중소기업은행, 후순위)') keeps the
# line break after the first line as a newline character instead of letting R224 glue the lines. The reader of the
# value column then knows the first line is the printed amount of the cell (report_lines.split_amount_with_tail).
# Notes only (like R296); a row that R296/R304 already marked has no '&cr;' left.
_R427_FIRST_LINE_BREAK = True
_R427_FIRST = re.compile(rb"(\s*\(?-?\d{1,3}(?:,\d{3})+\)?[ \t]*)&cr;(?=\s*\S)")
# R427-b (2026-12-23): the first line may carry its own '원' ('42,800원&cr;2018년 2월 20일을 기산일로…', 교환가격). The reader sees
# raw bytes, so '원' is matched in both file encodings (cp949 \xbf\xf8, utf-8 \xec\x9b\x90).
_R427B_WON_SUFFIX = True
_R427_FIRST_WON = re.compile(rb"(\s*\(?-?\d{1,3}(?:,\d{3})+\)?(?:\xbf\xf8|\xec\x9b\x90)?[ \t]*)&cr;(?=\s*\S)")
_R427_MORE = re.compile(rb"\d{1,3}(?:,\d{3})+|\d{4,}")
# R427-c (2026-12-24): (1) the cell may be wrapped in one plain <SPAN>...</SPAN> ('<SPAN>25,500,000 &cr;4매 </SPAN>', a 합계 row of
# a 담보제공자산 table), (2) the only later line may be a small count with its unit ('4매', '3주', '2좌') instead of a second amount.
# The units are matched in both file encodings (cp949 / utf-8).
_R427C_SPAN_AND_COUNT = True
_R427C_UNITS = "|".join(re.escape(u.encode(e)).decode("latin-1") for u in ("매", "주", "좌") for e in ("cp949", "utf-8"))
# R427-d (2026-12-25): the later lines may be several counts ('28,100,000 &cr;4매&cr;2대'): every later line is a small count with
# a unit (매/주/좌/대). Switch off = only a single count line as before.
_R427D_MULTI_COUNT_TAIL = True
_R427D_UNITS = "|".join(re.escape(u.encode(e)).decode("latin-1") for u in ("매", "주", "좌", "대") for e in ("cp949", "utf-8"))
_R427D_COUNT_TAIL = re.compile(rb"(?:\s*\d{1,3}[ \t]*(?:" + _R427D_UNITS.encode("latin-1") + rb")[ \t]*(?:&cr;)?)+\s*(?:</SPAN>)?\s*")
_R427C_SPAN_OPEN = re.compile(rb"\s*<SPAN\b[^>]*>\s*")
_R427C_COUNT_TAIL = re.compile(rb"\s*\d{1,3}[ \t]*(?:" + _R427C_UNITS.encode("latin-1") + rb")[ \t]*(?:</SPAN>)?\s*")


def _break_first_line_amount(raw: bytes) -> bytes:
    if b"&cr;" not in raw:
        return raw
    starts, notes = _note_section_starts(raw)
    if not any(notes):
        return raw

    def cell(m):
        c = m.group(0)
        body = m.group(2)
        pre = b""
        if _R427C_SPAN_AND_COUNT and body.count(b"<") == 2 and body.rstrip().endswith(b"</SPAN>"):
            sm = _R427C_SPAN_OPEN.match(body)
            if sm:
                pre, body_in = body[:sm.end()], body[sm.end():]
            else:
                return c
        else:
            body_in = body
        fm = (_R427_FIRST_WON if _R427B_WON_SUFFIX else _R427_FIRST).match(body_in)
        if not fm or (b"<" in body_in and not pre):
            return c
        rest = body_in[fm.end():]
        count_tail = _R427C_SPAN_AND_COUNT and (_R427C_COUNT_TAIL.fullmatch(rest) is not None
                                                or (_R427D_MULTI_COUNT_TAIL and _R427D_COUNT_TAIL.fullmatch(rest) is not None))
        if not ((_R427_MORE.search(rest) and not pre) or count_tail):      # a SPAN-wrapped cell is read only for the count tail
            return c
        return c.replace(body, pre + fm.group(1) + b"&#10;" + rest, 1)

    def fix(m):
        tr = m.group(0)
        i = bisect.bisect_right(starts, m.start()) - 1
        if i < 0 or not notes[i] or b"&cr;" not in tr:
            return tr
        first = _CELL_BLOCK.search(tr)
        if first is None or b"&cr;" in first.group(2):
            return tr          # a multi-line label cell is a stacked row (R296/R304 or left alone): no label for line 1 alone
        return _CELL_BLOCK.sub(cell, tr)

    return _TR_BLOCK.sub(fix, raw)


def _break_note_dash_lines(raw: bytes) -> bytes:
    """R525 applies to the notes only, like R296 / R427 (see `_R525_DASH_LINES_BREAK`)."""
    if b"&cr;" not in raw or not _R525_DASH_LINES_BREAK.search(raw):
        return raw
    starts, notes = _note_section_starts(raw)
    if not any(notes):
        return raw

    def fix(m):
        i = bisect.bisect_right(starts, m.start()) - 1
        return m.group(0) if i < 0 or not notes[i] else m.group(1).replace(b"&cr;", b"&#10;")

    return _R525_DASH_LINES_BREAK.sub(fix, raw)


def _join_minus_over_source_newline(raw: bytes) -> bytes:
    """R534 applies to the notes only, like R525 (see `_R534_MINUS_BLANK_SPAN`)."""
    if not _R534_MINUS_BLANK_SPAN.search(raw):
        return raw
    starts, notes = _note_section_starts(raw)
    if not any(notes):
        return raw

    def fix(m):
        i = bisect.bisect_right(starts, m.start()) - 1
        return m.group(0) if i < 0 or not notes[i] else m.group(1) + m.group(2)

    return _R534_MINUS_BLANK_SPAN.sub(fix, raw)


def sanitize_dart_xml(raw: bytes) -> bytes:
    """파싱 전 원문 이스케이프 복구. 순서 주의 — '&' 를 먼저 고쳐야 뒤에서 넣는
    &quot;/&lt; 가 다시 이스케이프되지 않는다."""
    if _R534_SOURCE_NEWLINE_AFTER_MINUS:
        raw = _join_minus_over_source_newline(raw)             # R534 — before any `&cr;` becomes a newline
    if _R532_SPAN_SPLIT_AMOUNT:
        raw = _join_span_split_amount(raw)                     # R532 — first: the rules below look at whole printed amounts
    out = _mark_stacked_rows(raw) if _R296_STACKED_ROWS else raw
    if _R427_FIRST_LINE_BREAK:
        out = _break_first_line_amount(out)                    # R427 — after R296, before R224
    out = _AMOUNT_STACK_BREAK.sub(b"&#10;", out)               # R246 — before R224 deletes &cr;
    if _R496_WRAPPED_AMOUNT_BREAK:
        out = _R496_CLOSED_BEFORE.sub(rb"\1&#10;", out)         # R496 — R246 across a SPAN / P wrapper
        out = _R496_OPENED_AFTER.sub(rb"\1&#10;", out)
    if _R506_SHORT_LINE_BREAK and b"&cr;" in out:
        out = _break_short_line_amount(out)                    # R506 — after R246, before R224
    if _R413_IDENTICAL_LINES:
        out = _R413_IDENTICAL_LINES_BREAK.sub(rb">\1\2&#10;", out)   # R413 — before R224
    if _R296B_DASH_FIRST_LINE:
        out = _DASH_FIRST_LINE_BREAK.sub(b"&#10;", out)
    if _R301_DASH_LINES:
        out = _DASH_LINES_BREAK.sub(lambda m: m.group(1).replace(b"&cr;", b"&#10;"), out)
    if _R525_DASH_BLANK_LINES:
        out = _break_note_dash_lines(out)                      # R525 — after R246 / R296-b / R301, before R224
    if _R274_STACKED_ROW_DIGIT_BREAK:
        out = _break_stacked_row_digits(out)
    out = _NAMED_ENTITY.sub(_resolve_named_entity, out)    # R224 — must run first
    out = _BAD_AMP.sub(b"&amp;", out)
    out = _BAD_ATTR_QUOTE.sub(rb'="&quot;\1&quot;"', out)
    # 위에서 못 잡은 나머지 형태(양끝 2개·끝 2개·중간)를 구조로 마저 처리한다.
    # 이미 &quot; 로 바뀐 값은 날 따옴표가 없어 여기서 다시 건드리지 않는다.
    out = _ATTR_VALUE_RE.sub(_escape_attr_quotes, out)
    return _BAD_LT.sub(b"&lt;", out)


# ★2026-09-12 설계(`docs/plans/parser_source_fallback_cascade_design_2026-09-12.md`
#   §3 "[0] 원문 손상 감지") — 솔트웨어 20220802000208 실측 발견: DART OpenDART
#   `document.xml` API의 **archive 원본 자체**가 한글을 리터럴 '?'(0x3F)로 치환한
#   채 손상돼 있었다(재다운로드해도 바이트까지 완전 동일함을 직접 확인 — 저희 다운로드/
#   인코딩 처리 문제가 아니라 DART 서버 측 archive 손상, R76 "2001년 접수분 인코딩
#   손상"과 같은 계열이 2022년 필링에서도 재현). 이런 파일은 인코딩을 아무리 잘 감지해도
#   복구가 안 되므로(한글이 이미 파괴됨), 파싱을 시도하기 전에 걸러 다른 소스(PDF/HTML)로
#   넘어갈 신호를 남긴다.
#   임계치 검증(2026-09-12, 연도별 샘플 200건, `raw_report` DB 무작위 표본): 정상 파일
#   비율 최대 0.0001(0.01%, 진짜 물음표 몇 개), 손상 파일(솔트웨어) 0.1098(11%) — 1000배
#   격차. 1%(0.01)를 임계치로 잡아도 오탐 여지가 사실상 없다.
_CORRUPTION_QMARK_THRESHOLD = 0.01

# ★2026-09-17 — 손상 확인·대응이 이미 끝난 rcept는 재스캔·재적재 때마다 같은
# `logger.warning`이 반복 출력돼 "새 문제처럼" 보인다(사용자 지적, 폴백 재스캔
# 로그에서 재확인). 판정 자체(반환값 None)는 그대로 두고 — 재파싱해도 여전히
# 못 읽는 게 사실이므로 — 로그 레벨만 낮춰 노이즈를 줄인다.
#
# ★등재 기준(사용자 지시, 2026-09-17 같은 날 정정) — **사용자가 직접 DART 원문
# (XML이 손상됐으면 PDF/HTML 등 대체 원문)을 함께 열어 "이 rcept는 알려진 문제"로
# 확정한 것만** 여기 넣는다. 내부 항등식 검산(자산=부채+자본 등)처럼 DB 안에서만
# 끝나는 간접 확인은 이 기준을 충족하지 않는다 — R9("검증은 집계가 아니라 원문
# 대조로") 원칙을 이 태깅에도 그대로 적용. 등재 시 근거(확인 날짜·확인자·원문
# 링크)를 항목 옆 주석에 남긴다.
_KNOWN_CORRUPTED_TRIAGED_RCEPTS: frozenset[str] = frozenset({
    # 솔트웨어 2022 H1 — 사용자가 2026-09-17 DART 웹뷰(https://dart.fss.or.kr/
    # dsaf001/main.do?rcpNo=20220802000208)에서 "Ⅲ-2.연결재무제표" 섹션을 직접
    # 열어 "연결 해당사항 없습니다"로 명시돼 있음을 확인 — consolidated 0행(DB
    # 현재 상태)이 맞다, 손상으로 인한 유실이 아니다. separate 는 PDF 복구값이
    # report_lines에 있고(BS 항등식은 맞음, 2026-09-17 내부 검산) 사람이 직접
    # 원문 숫자까지 대조하지는 않았음 — 필요해지면 마저 확인할 것.
    "20220802000208",
})


def _corruption_ratio(raw: bytes) -> float:
    """원문 바이트에서 리터럴 '?'(0x3F) 비율. 인코딩 감지·디코딩과 무관하게 바이트
    레벨에서 바로 잴 수 있다(손상이 이미 원본 바이트에 있으므로)."""
    return raw.count(b"?") / len(raw) if raw else 0.0


def _parse_xml_file(file_path: Path) -> Optional[etree._Element]:
    """
    DART XML 파일 파싱. 인코딩 자동 감지 (UTF-8 → EUC-KR 폴백).

    구형 DART XML(~2010년대)은 XML 선언이 UTF-8이지만
    실제로는 EUC-KR로 저장된 경우가 많음.
    바이트 분포로 실제 인코딩을 감지 후 파싱.

    파싱 전 sanitize_dart_xml() 로 원문 이스케이프를 복구한다(위 주석 참조).

    ★원문 손상(위 `_corruption_ratio` 참고) 감지 시 파싱을 시도하지 않고 `None`을
    반환한다 — 인코딩 문제가 아니라 원본 텍스트 자체가 파괴된 것이라, 여기서
    이것저것 시도해봐야 복구되지 않는다. 호출부는 기존 "XML 루트 없음"과 동일하게
    처리하되(대부분 이미 `if root is None` 가드가 있음), 이 케이스는 별도 소스
    (PDF/HTML) 전환을 검토해야 한다(설계문서 §3 [B]).
    """
    # NFC path from the DB / a test vs NFD folder name on the NAS (collector/raw_paths.py, 2026-11-17).
    from collector.raw_paths import on_disk
    with open(on_disk(file_path), "rb") as f:
        raw = f.read()

    ratio = _corruption_ratio(raw)
    if ratio > _CORRUPTION_QMARK_THRESHOLD:
        # 파일명 = rcept_no.xml 관례(collector 저장 규칙) — 이미 확인·대응된 건은
        # 조용히(debug) 넘긴다, 처음 보는 건은 그대로 warning으로 표면화한다.
        log = (logger.debug if file_path.stem in _KNOWN_CORRUPTED_TRIAGED_RCEPTS
               else logger.warning)
        log(
            f"[dart_xml_parser] 원문 손상 의심: {file_path} — "
            f"'?' 치환비율 {ratio:.1%} > 임계치 {_CORRUPTION_QMARK_THRESHOLD:.0%}. "
            f"DART archive 자체 손상 가능성(재다운로드 무효) — PDF/HTML 소스 전환 검토 필요."
        )
        return None

    actual_enc = _detect_xml_encoding(raw)
    raw = sanitize_dart_xml(raw)
    xml_parser = etree.XMLParser(recover=True)

    if actual_enc == "utf-8":
        # ── UTF-8: 원본 그대로 파싱 ────────────────────────────────
        try:
            root = etree.fromstring(raw, xml_parser)
            if root is not None:
                return root
        except Exception:
            pass
    else:
        # ── EUC-KR: 디코딩 후 UTF-8로 변환 ────────────────────────
        try:
            text = raw.decode("euc-kr", errors="replace")
            raw_utf8 = text.encode("utf-8")
            # XML 선언의 인코딩 표기를 utf-8로 교체
            raw_utf8 = re.sub(
                rb'encoding\s*=\s*"[^"]*"', b'encoding="utf-8"', raw_utf8, count=1
            )
            root = etree.fromstring(raw_utf8, xml_parser)
            if root is not None:
                return root
        except Exception:
            pass

    # ── 최후 수단: UTF-8 강제 지정 ─────────────────────────────────
    try:
        xml_parser_forced = etree.XMLParser(recover=True, encoding="utf-8")
        root = etree.fromstring(raw, xml_parser_forced)
        return root
    except Exception:
        return None


def _detect_xml_encoding(raw: bytes) -> str:
    """
    DART XML 파일의 실제 인코딩 추정.

    전략:
    1. strict UTF-8 decode 성공 → "utf-8"  (가장 신뢰)
    2. UTF-8 실패 시 EUC-KR 특징 바이트 분포로 판단

    주의: 이전의 0xB0~0xFE 카운팅 방식은 UTF-8 한글 연속 바이트
    (0x80~0xBF)가 0xB0~0xBF 구간과 겹쳐 오탐지가 발생했음.
    """
    # ── 1순위: strict UTF-8 검증 ──────────────────────────────────────
    try:
        raw.decode("utf-8")
        return "utf-8"
    except (UnicodeDecodeError, ValueError):
        pass

    # ── 2순위: EUC-KR 특징 바이트 분포 ───────────────────────────────
    # EUC-KR 한글: 첫 바이트 0xB0~0xC8, 두 번째 바이트 0xA1~0xFE
    # UTF-8에서 0xC0~0xC1, 0xF5~0xFF는 사용하지 않음
    # → 0xC0 이상 바이트가 있으면 EUC-KR 강력 지시
    sample = raw[:5000]
    high_bytes = sum(1 for b in sample if b >= 0xC0)
    if high_bytes > 10:
        return "euc-kr"

    return "utf-8"


def _extract_meta(root: etree._Element, result: ParseResult) -> None:
    """SUMMARY/COVER 블록에서 메타데이터 추출"""
    fin_type_found = False

    for extraction in root.findall(".//EXTRACTION"):
        acode = extraction.get("ACODE", "")
        value = (extraction.text or "").strip()
        if acode == "FIN_TYPE":
            result.fin_type = value  # A=연결있음, B=별도만
            fin_type_found = True
        elif acode == "IFRS_YN":
            result.is_ifrs = (value.upper() == "Y")

    # FIN_TYPE 태그 없는 경우 (분기보고서 일부):
    # TITLE / P 태그에서 연결 여부 자동 탐지
    if not fin_type_found:
        for title in root.findall(".//TITLE"):
            text = ''.join(title.itertext()).strip()
            if "연결재무" in text or "연결 재무" in text or "요약연결" in text:
                result.fin_type = "A"
                fin_type_found = True
                break
        if not fin_type_found:
            for p in root.findall(".//P"):
                text = ''.join(p.itertext()).strip()
                if "요약연결재무정보" in text or "연결재무제표" in text:
                    result.fin_type = "A"
                    break

    # 보고기간 종료일 탐색 (COVER의 TU 태그)
    for tu in root.findall(".//TU"):
        aunit = tu.get("AUNIT", "")
        if aunit == "PERIODTO":
            aunitvalue = tu.get("AUNITVALUE", "")
            if aunitvalue:
                logger.debug(f"보고기간 종료일: {aunitvalue}")
                break


def _detect_track(root: etree._Element) -> str:
    """
    파일이 Track A (진짜 XBRL ACODE 방식) 인지 Track B 인지 결정.

    판단 기준 (엄격): TE 태그의 ACODE 속성이 실제 XBRL 표준 네임스페이스를 사용할 때만 Track A.
    - "ifrs-full_*" 또는 "dart_*" (with ACONTEXT) → Track A
    - DART 독자 코드("LST_BASE", "STK_KND_TOT" 등) → Track B

    주의: dart4.xsd, FORMULA-VERSION ≥ 5.x 라도 현재(2026.05) DART 공시는
    TE 태그에 DART 독자 ACODE를 사용함. 재무제표 데이터는 TABLE/TD 구조로 제공.
    """
    # TE 태그에서 진짜 XBRL ACODE 존재 여부 확인
    # 주의: XBRL 섹션이 문서 앞부분이 아닌 중간에 위치하는 경우가 있으므로
    # 앞 100개만 샘플링하지 않고 전체 탐색 (10개 찾으면 조기 종료)
    te_elements = root.findall(".//TE[@ACODE]")
    xbrl_count = 0
    for te in te_elements:  # 전체 스캔 (10개 찾으면 break)
        acode = te.get("ACODE", "")
        acontext = te.get("ACONTEXT", "")
        if (acode.startswith("ifrs-full_") or acode.startswith("dart_")) and acontext:
            xbrl_count += 1
            if xbrl_count >= 10:
                break  # 충분히 확인됨 → 조기 종료

    # XBRL ACODE가 10개 이상이면 Track A
    if xbrl_count >= 10:
        return "A"

    return "B"


# ── Track A: ACODE 기반 파싱 ─────────────────────────────────────────

# XBRL ACODE → 표준 account_code 매핑 (ifrs-full 주요 항목)
_ACODE_TO_STANDARD: dict[str, str] = {
    # Balance Sheet
    "ifrs-full_Assets":                        "bs.total_assets",
    "ifrs-full_CurrentAssets":                 "bs.current_assets",
    "ifrs-full_CashAndCashEquivalents":        "bs.cash",
    "ifrs-full_CurrentFinancialAssets":        "bs.short_term_investment",
    "ifrs-full_TradeAndOtherCurrentReceivables": "bs.trade_receivables",
    "ifrs-full_Inventories":                   "bs.inventory",
    "ifrs-full_NoncurrentAssets":              "bs.noncurrent_assets",
    "ifrs-full_PropertyPlantAndEquipment":     "bs.ppe",
    "ifrs-full_RightofuseAssets":              "bs.right_of_use_asset",
    "ifrs-full_IntangibleAssetsOtherThanGoodwill": "bs.intangibles",
    "ifrs-full_Goodwill":                      "bs.goodwill",
    "ifrs-full_Liabilities":                   "bs.total_liabilities",
    "ifrs-full_CurrentLiabilities":            "bs.current_liabilities",
    "ifrs-full_CurrentBorrowings":             "bs.short_term_debt",
    "ifrs-full_NoncurrentLiabilities":         "bs.noncurrent_liabilities",
    "ifrs-full_NoncurrentBorrowings":          "bs.long_term_debt",
    "ifrs-full_Equity":                        "bs.total_equity",
    "ifrs-full_RetainedEarnings":              "bs.retained_earnings",
    "ifrs-full_IssuedCapital":                 "bs.paid_in_capital",
    "ifrs-full_TreasuryShares":                "bs.treasury_stock",
    # Income Statement
    "ifrs-full_Revenue":                       "is.revenue",
    "ifrs-full_GrossProfit":                   "is.gross_profit",
    "ifrs-full_ProfitLossFromOperatingActivities": "is.operating_income",
    "ifrs-full_FinanceIncome":                 "is.finance_income",
    "ifrs-full_FinanceCosts":                  "is.finance_cost",
    "ifrs-full_ProfitLossBeforeTax":           "is.ebt",
    "ifrs-full_IncomeTaxExpenseContinuingOperations": "is.tax_expense",
    "ifrs-full_ProfitLoss":                    "is.net_income",
    "ifrs-full_BasicEarningsLossPerShare":     "is.eps_basic",
    # Cash Flow
    "ifrs-full_CashFlowsFromUsedInOperatingActivities": "cf.operating",
    "ifrs-full_CashFlowsFromUsedInInvestingActivities": "cf.investing",
    "ifrs-full_CashFlowsFromUsedInFinancingActivities": "cf.financing",
    "ifrs-full_PurchaseOfPropertyPlantAndEquipment": "cf.capex",
    # 배당금 지급: 두 가지 XBRL 분류 모두 매핑
    # ifrs-full_DividendsPaid = 자본변동표 배당 (간혹 CF에서도 사용)
    # ifrs-full_DividendsPaidClassifiedAsFinancingActivities = CF 재무활동 배당 (K-IFRS 주류)
    "ifrs-full_DividendsPaid":                                    "cf.dividends_paid",
    "ifrs-full_DividendsPaidClassifiedAsFinancingActivities":     "cf.dividends_paid",
    "ifrs-full_DividendsPaidClassifiedAsOperatingActivities":     "cf.dividends_paid",
    # 인수합병 관련
    "ifrs-full_CashFlowsUsedInObtainingControlOfSubsidiariesOrOtherBusinessesClassifiedAsInvestingActivities": "cf.acquisition_of_subsidiaries",
    # 무형자산 취득
    "ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities": "cf.capex_intangible",
    "ifrs-full_AcquisitionOfIntangibleAssets": "cf.capex_intangible",
}

# ACONTEXT 파싱: 기간 타입 추출
#
# DART XBRL ACONTEXT 포맷 (두 가지 변형):
#   1. 구형(Plan 문서 기준): CFY2026eFQA → 당기 Q1 누적
#   2. 신형(실측):           CFY2024dFY  → 당기 연간
#                           PFY2023eFY  → 전기 연간 (BS 기준)
#                           BPFY2022dFY → 전전기 연간 (2년 전)
#
# 접두사 의미:
#   C   = 당기 (Current)  → col_index=0
#   P   = 전기 (Prior)    → col_index=1
#   BPF = 전전기 시작      → col_index=2  (BPFY2022dFY 형식)
#
# 기간 구분:
#   [de]FY  = 연간 (annual)
#   [de]FH  = 반기 (half-year)
#   [de]FQ  = 분기 (quarter, 3개월)
#   [de]FQA = Q1~Q3 누적 (cumulative_ytd)
#   [de]FHA = H1 누적 (cumulative_ytd)
#
# BPFY 패턴은 별도 regex로 먼저 처리 (BP+P 충돌 방지)
_ACONTEXT_BP_PATTERN = re.compile(
    r'BPFY\d{4}[de]F(?P<period>[QHYA])(?P<accum>A?)'
)
_ACONTEXT_PERIOD_PATTERN = re.compile(
    r'(?P<rel>[CP])FY\d{4}[de]F(?P<period>[QHYA])(?P<accum>A?)'
)


def _parse_acontext(acontext: str) -> tuple[str, int]:
    """
    ACONTEXT 문자열에서 (period_type, col_index)를 반환.

    Returns:
        period_type: 'annual' / 'cumulative_ytd' / 'point_in_time'
        col_index: 0=당기, 1=전기, 2=전전기
    """
    if not acontext:
        return "annual", 0

    def _period_from_match(m) -> str:
        period = m.group("period")
        accum  = m.group("accum")
        if period in ("Q", "H") and accum == "A":
            return "cumulative_ytd"
        elif period in ("Y", "A"):
            return "annual"
        else:
            return "point_in_time"

    # 1순위: BPFY (전전기) 패턴 먼저 체크 — CP 패턴과 충돌 방지
    bp_m = _ACONTEXT_BP_PATTERN.search(acontext)
    if bp_m:
        return _period_from_match(bp_m), 2

    # 2순위: C/P FY 패턴
    m = _ACONTEXT_PERIOD_PATTERN.search(acontext)
    if not m:
        return "annual", 0

    rel   = m.group("rel")     # C=당기, P=전기
    col_index = 0 if rel == "C" else 1

    return _period_from_match(m), col_index


def _parse_track_a(root: etree._Element, result: ParseResult) -> None:
    """
    Track A: TE 태그의 ACODE/ACONTEXT 속성으로 직접 추출.
    정확도 최고, 퍼지매칭 불필요.
    미등록 ACODE는 skip → Track B hybrid에서 텍스트 기반 보완.
    """
    # 연결/별도 구분: ACONTEXT에 Consolidated/Separate 포함
    te_elements = root.findall(".//TE[@ACODE]")

    for te in te_elements:
        acode = te.get("ACODE", "")
        acontext = te.get("ACONTEXT", "")
        aunit = te.get("AUNIT", "KRW")
        # TE의 텍스트는 직접 te.text 또는 <P> 자식 태그 안에 있을 수 있음
        # 예: <TE ACODE="..."><P>(4,196,698)</P></TE>
        raw_text = (te.text or "").strip()
        if not raw_text:
            # <P> 자식에서 텍스트 추출
            p_child = te.find("P")
            if p_child is not None:
                raw_text = (p_child.text or "").strip()
        # <P> 안에도 없으면 전체 텍스트 노드 결합 시도
        if not raw_text:
            raw_text = "".join(te.itertext()).strip()

        if not acode or not raw_text:
            continue

        # 표준 코드 매핑
        # Track A는 ACODE → _ACODE_TO_STANDARD 직접 매핑만 사용.
        # ACODE가 _ACODE_TO_STANDARD에 없으면 즉시 skip (mapper 호출 불필요).
        # 이유: mapper.map()은 텍스트 기반 퍼지매칭이라 XBRL 태그명에 맞지 않음.
        #       Track B가 동일 파일에서 텍스트 기반 계정을 보완 추출함.
        if acode in _ACODE_TO_STANDARD:
            account_code = _ACODE_TO_STANDARD[acode]
            confidence = 1.0
        else:
            continue  # 미등록 ACODE → skip (Track B에서 보완)

        # 연결/별도 구분
        if "Consolidated" in acontext or "_CON" in acontext.upper():
            statement_type = "consolidated"
            fs_prefix = _fs_prefix_from_code(account_code) + "_C"
        elif "Separate" in acontext or "_SEP" in acontext.upper():
            statement_type = "separate"
            fs_prefix = _fs_prefix_from_code(account_code) + "_S"
        else:
            # 기본값: FIN_TYPE A이면 연결, B이면 별도
            if result.fin_type == "A":
                statement_type = "consolidated"
                fs_prefix = _fs_prefix_from_code(account_code) + "_C"
            else:
                statement_type = "separate"
                fs_prefix = _fs_prefix_from_code(account_code) + "_S"

        # 기간 타입 및 col_index
        period_type, col_index = _parse_acontext(acontext)

        # Track A: ACODE 기반이므로 _ACODE_TO_STANDARD에 없는 항목은 저장하지 않음
        # (알 수 없는 XBRL 표준 태그를 unknown.*로 저장하면 financial_facts 비대화 & unknown_accounts 오염)
        if account_code.startswith("unknown."):
            continue

        # 금액 파싱
        # ADECIMAL 속성으로 단위 결정: ADECIMAL="-6" → 백만원(×10^6), "-3" → 천원(×10^3)
        # unit_multiplier 기본값(1)보다 ADECIMAL이 더 정확하므로 우선 사용
        adecimal_str = te.get("ADECIMAL", "")
        try:
            adecimal = int(adecimal_str)
            # ADECIMAL은 소수점 자릿수(-n = n자리 반올림 → 단위 10^n)
            unit_mult = 10 ** (-adecimal) if adecimal < 0 else 1
        except (ValueError, TypeError):
            unit_mult = result.unit_multiplier

        amount = parse_amount(raw_text, unit_mult)

        result.facts.append(FactRow(
            fs_type=fs_prefix,
            statement_type=statement_type,
            period_type=period_type,
            account_code=account_code,
            account_name_raw=acode,  # ACODE를 원문으로 저장
            period_end=None,         # TODO: ACONTEXT에서 날짜 파싱
            fiscal_year=result.fiscal_year,
            fiscal_period=result.fiscal_period,
            amount=amount,
            col_index=col_index,
            row_order=0,
            is_subtotal=False,
            unit_multiplier=result.unit_multiplier,
            source_format="xbrl_acode",
            extraction_confidence=confidence,
            parser_track="A",
        ))


def _fs_prefix_from_code(account_code: str) -> str:
    """account_code 접두어에서 재무제표 종류 판단"""
    if account_code.startswith("bs."):
        return "BS"
    elif account_code.startswith("is."):
        return "IS"
    elif account_code.startswith("cf."):
        return "CF"
    elif account_code.startswith("note."):
        return "NOTE"
    return "BS"


# ── Track B: TITLE+텍스트 기반 파싱 ──────────────────────────────────

_FS_TYPE_MAP = {
    "BS_C": ("consolidated", "point_in_time", "BS_C"),
    "IS_C": ("consolidated", "cumulative_ytd", "IS_C"),
    "CF_C": ("consolidated", "cumulative_ytd", "CF_C"),
    "BS_S": ("separate",     "point_in_time", "BS_S"),
    "IS_S": ("separate",     "cumulative_ytd", "IS_S"),
    "CF_S": ("separate",     "cumulative_ytd", "CF_S"),
    "NOTE_C": ("consolidated", "annual", "NOTE_C"),
    "NOTE_S": ("separate",     "annual", "NOTE_S"),
}


def _extract_note_da(
    root: etree._Element,
    result: ParseResult,
    fiscal_year: int,
) -> None:
    """
    현금흐름표 주석에서 D&A(감가상각비·무형자산상각비) 추출 → result.facts에 추가.

    추출 결과: note.depreciation, note.amortization, note.rou_depreciation, note.da_total
    연간 보고서(FY)에만 실행.
    """
    try:
        da_facts = extract_da_from_cf_notes(root)
    except Exception as e:
        logger.debug(f"note_extractor 오류 ({result.rcept_no}): {e}")
        return

    for nf in da_facts:
        # col_index 0 = 당기(fiscal_year), 1 = 전기(fiscal_year-1)
        fy = fiscal_year - nf.col_index
        fs_type   = "NOTE_C" if nf.is_consolidated else "NOTE_S"
        stmt_type = "consolidated" if nf.is_consolidated else "separate"

        # da_total은 이미 절대금액(unit_multiplier=1)으로 계산됨
        # 나머지는 unit_multiplier가 적용된 절대금액
        # FactRow는 amount를 원 단위로 저장하므로 unit_multiplier=1 처리
        result.facts.append(FactRow(
            fs_type=fs_type,
            statement_type=stmt_type,
            period_type="annual",
            account_code=nf.account_code,
            account_name_raw=nf.account_name_raw,
            period_end=None,        # NOTE는 period_end 없음
            fiscal_year=fy,
            fiscal_period="FY",
            amount=nf.amount,       # 이미 원 단위 절대금액
            col_index=nf.col_index,
            row_order=None,
            is_subtotal=(nf.account_code == "note.da_total"),
            unit_multiplier=1,      # 이미 배수 적용됨
            source_format="note_xml",
            extraction_confidence=0.95,
            parser_track=result.parser_track,
        ))


def _parse_track_b(
    root: etree._Element,
    result: ParseResult,
    fiscal_year: int,
    fiscal_period: str,
) -> None:
    """
    Track B: TITLE 기반 섹션 탐지 + 텍스트 매핑.

    Fallback:
      - 연간 보고서: TITLE 기반 섹션 탐지 (재무상태표/손익계산서/현금흐름표)
      - 분기/반기 보고서에서 섹션 미탐지 시: '요약재무정보' 테이블 파싱
    """
    mapper = get_mapper()
    sections = detect_sections(root)

    # 연간 보고서: BS는 point_in_time, IS/CF는 annual
    # 반기/분기: IS/CF는 cumulative_ytd
    is_annual = (fiscal_period == "FY")

    for section_code, title_elem in sections.items():
        if title_elem is None:
            continue

        # 연결/별도 여부에 따라 FIN_TYPE 체크
        statement_type, period_type, fs_type = _FS_TYPE_MAP[section_code]
        if statement_type == "consolidated" and result.fin_type == "B":
            continue  # 연결 없는 기업의 연결 섹션 무시

        # 반기/분기는 IS/CF가 누적(cumulative_ytd)
        if not is_annual and fs_type in ("IS_C", "CF_C", "IS_S", "CF_S"):
            period_type = "cumulative_ytd"

        # 단위 탐지
        unit = detect_unit_from_section(title_elem)

        # 테이블 탐색
        tables = find_section_tables(title_elem)
        if not tables:
            logger.debug(f"테이블 없음: {section_code}")
            continue

        # 헤더 날짜는 첫 번째 테이블에서 추출
        period_dates = detect_periods_from_header(tables[0])

        # 데이터 테이블: TR이 가장 많은 테이블 우선 (첫 테이블은 보통 헤더만)
        data_tables = sorted(tables, key=lambda t: len(t.findall(".//TR")), reverse=True)

        for table in data_tables:
            rows = extract_rows(table, multiplier=unit)

            for row in rows:
                if not row.account_name:
                    continue

                # 계정과목 표준화 (fs_section 전달로 섹션 우선 매핑)
                # fs_type "IS_C" → "is", "CF_S" → "cf", "NOTE_C" → "note" 등
                _fs_section = fs_type.split("_")[0].lower() if fs_type else None
                mapping: MappingResult = mapper.map(row.account_name, fs_section=_fs_section)

                # Track A와 동일하게 미매핑 계정은 financial_facts에 저장하지 않음.
                # unknown.* 계정은 unknown_accounts 테이블에만 기록되므로 데이터 손실 없음.
                # (재파싱 없이 account_maps 추가 후 DB UPDATE로 소급 적용 가능)
                if mapping.account_code.startswith("unknown."):
                    # unknown_accounts 테이블 추적을 위해 별도 기록
                    from parser.common.amount_normalizer import normalize_account_name as _norm
                    norm = _norm(row.account_name)[:300]
                    if norm not in result.unknown_accounts_seen:
                        result.unknown_accounts_seen[norm] = {
                            "fs_type": fs_type[:6],
                            "count": 0,
                        }
                    result.unknown_accounts_seen[norm]["count"] += 1
                    continue

                for col_idx, amount in enumerate(row.amounts):
                    period_end = None
                    if col_idx < len(period_dates):
                        try:
                            from datetime import date as date_cls
                            parts = period_dates[col_idx].split("-")
                            period_end = date_cls(int(parts[0]), int(parts[1]), int(parts[2]))
                        except Exception:
                            pass

                    result.facts.append(FactRow(
                        fs_type=fs_type,
                        statement_type=statement_type,
                        period_type=period_type,
                        account_code=mapping.account_code,
                        account_name_raw=row.account_name,
                        period_end=period_end,
                        fiscal_year=fiscal_year if col_idx == 0 else fiscal_year - col_idx,
                        fiscal_period=fiscal_period,
                        amount=amount,
                        col_index=col_idx,
                        row_order=row.row_order,
                        is_subtotal=row.is_subtotal,
                        unit_multiplier=unit,
                        source_format="xml_text",
                        extraction_confidence=mapping.confidence,
                        parser_track="B",
                    ))

    # ── Fallback: 분기/반기 요약재무정보 테이블 ─────────────────────────
    # 표준 섹션(BS/IS/CF)이 하나도 없으면 '요약재무정보' 테이블 시도
    core_found = any(
        title_elem is not None
        for code, title_elem in sections.items()
        if not code.startswith("NOTE")
    )
    if not core_found and fiscal_period != "FY":
        _parse_summary_tables(root, result, fiscal_year, fiscal_period, mapper)


def _parse_summary_tables(
    root: etree._Element,
    result: ParseResult,
    fiscal_year: int,
    fiscal_period: str,
    mapper,
) -> None:
    """
    분기/반기 '요약재무정보' 테이블 파싱 (표준 섹션 탐지 실패 시 fallback).

    테이블 구조:
      - 연결/별도 구분: P 태그 텍스트 ("가. 요약연결재무정보" / "나. 요약재무정보")
      - 단일 테이블에 BS + IS 항목 혼합
      - 계정과목 타입: account_code 접두어로 BS/IS 판별
    """
    summary = find_summary_tables(root)
    if not any(v is not None for v in summary.values()):
        return

    logger.debug(f"요약재무정보 fallback 파싱: {result.rcept_no}")

    for stmt_key, table_elem in summary.items():
        if table_elem is None:
            continue

        statement_type = "consolidated" if stmt_key == "consolidated" else "separate"
        if statement_type == "consolidated" and result.fin_type == "B":
            continue  # 연결 없는 기업

        # 단위 탐지 (부모 요소에서 탐색)
        unit = _detect_unit_near_table(table_elem)

        # 헤더에서 날짜 추출
        period_dates = detect_periods_from_header(table_elem)

        rows = extract_rows(table_elem, multiplier=unit)

        for row in rows:
            if not row.account_name:
                continue

            # Track A: ACODE 기반이므로 account_name에 한글 계정명이 있으면
            # fs_section 없이 매핑하고, 이후 code prefix로 fs_type 결정
            mapping: MappingResult = mapper.map(row.account_name)

            # 미매핑 계정은 저장하지 않음 (unknown_accounts 추적만)
            if mapping.account_code.startswith("unknown."):
                from parser.common.amount_normalizer import normalize_account_name as _norm
                norm = _norm(row.account_name)[:300]
                if norm not in result.unknown_accounts_seen:
                    result.unknown_accounts_seen[norm] = {
                        "fs_type": "BS_S",  # summary 테이블의 기본 섹션
                        "count": 0,
                    }
                result.unknown_accounts_seen[norm]["count"] += 1
                continue

            # 계정 타입에 따라 fs_type/period_type 결정
            code = mapping.account_code
            if code.startswith("bs."):
                fs_type = "BS_C" if statement_type == "consolidated" else "BS_S"
                period_type = "point_in_time"
            elif code.startswith("is."):
                fs_type = "IS_C" if statement_type == "consolidated" else "IS_S"
                period_type = "cumulative_ytd"
            elif code.startswith("cf."):
                fs_type = "CF_C" if statement_type == "consolidated" else "CF_S"
                period_type = "cumulative_ytd"
            else:
                # note.* 등 → 기본 분류 (저장은 됨)
                fs_type = "BS_C" if statement_type == "consolidated" else "BS_S"
                period_type = "point_in_time"

            for col_idx, amount in enumerate(row.amounts):
                period_end = None
                if col_idx < len(period_dates):
                    try:
                        from datetime import date as date_cls
                        parts = period_dates[col_idx].split("-")
                        period_end = date_cls(int(parts[0]), int(parts[1]), int(parts[2]))
                    except Exception:
                        pass

                result.facts.append(FactRow(
                    fs_type=fs_type,
                    statement_type=statement_type,
                    period_type=period_type,
                    account_code=mapping.account_code,
                    account_name_raw=row.account_name,
                    period_end=period_end,
                    fiscal_year=fiscal_year if col_idx == 0 else fiscal_year - col_idx,
                    fiscal_period=fiscal_period,
                    amount=amount,
                    col_index=col_idx,
                    row_order=row.row_order,
                    is_subtotal=row.is_subtotal,
                    unit_multiplier=unit,
                    source_format="xml_text",
                    extraction_confidence=mapping.confidence,
                    parser_track="B",
                ))


def _detect_unit_near_table(table_elem: etree._Element) -> int:
    """
    TABLE 인접 요소에서 단위 배수 탐지.

    우선순위:
      1. 표 자체 첫 행의 단위 셀 (가장 권위 있음)
      2. 표 바로 앞 요소부터 가까운 순서로 탐색한 '명시적 단위 선언'(원 포함)
    '단위: 원' 선언도 채택한다 → 원 단위 표 앞에 다른 표의 천원 선언이 있어도
    가장 가까운 선언(=그 표의 단위)을 쓰므로 ×1000 오적용을 막는다.
    """
    from parser.common.amount_normalizer import detect_unit_declaration

    # 1. 표 자체 첫 행 (가장 권위 있는 단위 선언)
    first_tr = table_elem.find(".//TR")
    if first_tr is not None:
        decl = detect_unit_declaration(''.join(first_tr.itertext()))
        if decl is not None:
            return decl

    parent = table_elem.getparent()
    if parent is None:
        return 1

    siblings = list(parent)
    try:
        idx = siblings.index(table_elem)
    except ValueError:
        return 1

    # 2. table 앞 5개 요소를 가까운 순서(역순)로 탐색 — 가장 가까운 단위 선언 채택
    for s in reversed(siblings[max(0, idx - 5):idx]):
        tag = s.tag.upper() if isinstance(s.tag, str) else ""
        if tag in ("P", "TABLE"):
            decl = detect_unit_declaration(''.join(s.itertext()))
            if decl is not None:
                return decl

    return 1
