"""R411 - what of the notes is loaded: current-period cells only, and no accounting-policy notes.

Layer 2 (reading scope). Nothing here changes a printed value, a label or a unit (R0-2): a cell is
either stored exactly as read or not stored at all.

Two exclusions (user decision 2026-12-04, plan docs/plans/note_current_period_only_2026-12-04.md):

1. Prior-period cells. The financial statements already load the current period only
   (`store_report_lines`: col_index == 0). A note column whose header names the prior period
   ('전기', '전기말', '전분기', '전반기' ...) is not stored. The header is read with the same
   function layer 3 uses (the `note_periods` segment reader; '전기요금' is not the prior period, a line break lost
   between header words - '전기말장부금액' - still is). A column with no period word in its header is kept, so is a table that holds
   a prior period in a table of its own (sibling tables) - telling those apart needs the table-level
   period judge (plan step "(다)"), which is not built yet.
2. Notes titled as accounting policy ('중요한 회계정책', '회계정책의 변경', '재무제표 작성기준 및
   중요한 회계정책', '유의적인 회계정책', '중요한 회계처리방침'). '일반사항', '회계추정' and
   notes that merely mention a policy are kept.

A note table without any title ('제목 없는 주석 본문') is kept (undecided, user will look at it).
"""
from __future__ import annotations

import re

from parser.common.note_periods import _segments

# Switch for the A/B measurement and for tests; the loader never turns it off.
_R411_NOTE_SCOPE = True
_R411_PRIOR_COLUMNS = True
_R411_POLICY_NOTES = True
_R411D_MARKER_ROWS = True            # R411-d: a marker row that prints no amount still opens/closes a block
_R421_MOVEMENT_TABLE_OPENING = True  # R421: '전기말' first row + '당기말' last row = the opening balance of a CURRENT-period movement table
_R411C_PRIOR_ROW_BLOCKS = True       # R411-c: rows under a prior-period ROW label ('전기말' ...) are not loaded
_R417C_ROLLOVER = True               # R417-c: '전기말/당기초' is the current opening balance; '당기 변동액' / '전기 변동액' are period words
_R417_BODY_PERIOD_BANNER = True      # R417: a period banner row INSIDE the table body re-labels the rows below it

_NUM_HEAD = re.compile(r"^\s*[0-9]+(?:\.[0-9]+)*\s*[\.\)]?\s*")
# Same normalisation as scripts/db_size_by_item.py: text before the first ':', note number
# removed, white space removed.
_POLICY_HEAD = re.compile(
    r"^(?:연결|별도)?(?:재무제표)?(?:작성기준(?:및|과)?)?(?:중요한|유의적인|주요)?(?:회계정책|회계처리방침)"
)


def title_head(section_path: str | None) -> str:
    head = (section_path or "").split(":")[0]
    return re.sub(r"\s+", "", _NUM_HEAD.sub("", head))


def is_accounting_policy_title(section_path: str | None) -> bool:
    return bool(_POLICY_HEAD.match(title_head(section_path)))


# A header whose line break was dropped glues the period word to the next word ('전기말&cr;장부금액' ->
# '전기말장부금액', '전 기장부 금액' -> '전기장부금액'). note_periods' word-boundary rule ('전기요금' is not the
# prior period) rejects those, so this module also accepts: the period word + 말/초 with anything after it, or
# the period word glued to a header word of the list below. Current-period words get the same reading, so a
# path like '당기말장부금액>전기말장부금액' still ranks by its first period word.
# R430 (2026-12-18, 메드팩토 20211115001162 table 43): '전기 신규계상액' / '당분기 신규계상액' are period banner rows of a
# roll-forward table ('전기 변동액' / '당분기 변동액' were read, these were not), so the prior 신규계상 rows were stored as current
# and the current 신규계상 rows stayed under the previous prior banner and were dropped.
_R430_NEW_ACCRUAL_BANNER = True
_HEADER_WORD = r"(?:장부|금액|잔액|합계|누적|3개월|취득|공정|기말|기초|손익|변동" + (r"|신규계상" if _R430_NEW_ACCRUAL_BANNER else "") + r")"
# R417-b: '당기손익인식금융부채' (FVTPL) is a category, not the current period: the 당기 before 손익인식 names no period
# R411-e: '당기손익으로 인식 :' / '당기손익-공정가치…' / '당기손익공정가치측정…' are the FVTPL / profit-or-loss CATEGORY, not the current
# period ('당기손익인식' was already excluded by R417-b), so the prior-period word later in the path decides
# R411-h: the FVTPL / OCI-reclassification CATEGORY words ('당기손익_공정가치…', '당기손익 재분류 미대상', '당반기 손익으로 인식')
# are no period word for 당기/당분기/당반기 alike
# R411-k (2026-12-25): '당기손익금융부채' / '당기손익금융자산처분손실' is the FVTPL category too; and a cost lead
# ('당3분기 비용으로 인식>…>전기', a row banner swallowed into the header) does not make a later bare prior column current
_R411K_LEAD = True
_FVTPL_FIN_LEAD = re.compile(r"^당(?:기|분기|반기)손익금융")
_COST_LEAD = re.compile(r"^당(?:기|분기|반기|[1-4]분기)(?:말)?비용으로인식")
_CAT = r"손익인식|손익으로|손익[-‐‑–—_]|손익공정|손익측정|손익재분류"
_R438_NUMBERED_QUARTER = True       # R438: '당3분기'·'전3분기'·'전년동기' are period words
_CUR_SEG = re.compile(r"^(?:당기(?!" + _CAT + r")|당분기(?!" + _CAT + r")|당반기(?!" + _CAT + r")|금기)(?:(?:말|초)|(?![가-힣])|(?=" + _HEADER_WORD + "))")
# R438 (2026-12-20): a quarter NUMBER makes the word unambiguous, so whatever is glued after it is the column's own word
# ('당3분기누적', '전1분기매출액', '전3분기말'): 전[1-4]분기 and 전년동기·전년동분기·전년동반기 are the prior period, 당[1-4]분기 the current one.
# NOT read: '전동기' (electric motor / generator assets, '전동기및발전기등'), a bare '3분기' / '분기말'.
_CUR_NUMQ_SEG = re.compile(r"^당[1-4]분기")
_PRIOR_NUMQ_SEG = re.compile(r"^(?:전[1-4]분기|전년동(?:기|분기|반기))")
# R411-b (2026-12-05): a prior-period word also counts when it is glued to the word that names what the
# column holds ('전기누계', '전기순이익', '전기 반기', '전기중간기간') and for the one before the prior
# period ('전전기', '전전기말'). Measured on the loaded notes: ~70k rows of those were left. NOT prior:
# '전기이월' (carried forward), '전기통신설비', '전기전자', '전기공사', '전기차', '전기요금',
# '전기오류수정' (an adjustment line), '전기확정', '전기조정' - the word after 전기 decides.
# R411-l (2026-12-26): a guarantee table prints '당 기>보증금액 | 전 기보증금액' (only the prior column has the word glued).
# '보증금액' only - '전기보증금' (an electricity deposit) stays unread.
_R411L_GUARANTEE_AMOUNT = True
_PRIOR_EXTRA = ("보증금액|" if _R411L_GUARANTEE_AMOUNT else "") + r"반기|누계|중간기간|순손익|순이익|포괄손익|총포괄손익|요약재무|지분법평가|처분확정|처리확정|처분일|분양수익|손상차손누계액|순손실|계약수익|재작성|단기매매증권|지급액|이자비용|계속영업|미반영손익|투자금액|당기순이익|및전[기분반]|주식수"   # R411-j: 주식수 (전기주식수); R411-f: 처리확정(일); R411-g: 처분일, 분양수익, 손상차손누계액, 순손실
_PRIOR_EXTRA_Q = r"매출액|매출|인식액|계약수익|공사수익|주식수"   # R411-h: 계약수익; R411-j: 주식수 (전분기주식수, 전반기주식수)   # only the quarter / half-year words are unambiguous with these
_SUFFIX = r"(?:(?:말|초)|(?![가-힣])|(?=" + _HEADER_WORD + "))"
_PRIOR_SEG = re.compile(
    r"^(?:(?:전전?기|직전기)(?:" + _SUFFIX + r"|(?=" + _PRIOR_EXTRA + r"))"
    r"|전전?(?:분기|반기)(?:" + _SUFFIX + r"|(?=" + _PRIOR_EXTRA + "|" + _PRIOR_EXTRA_Q + r")))")


# R490 (2026-12-30, 유안타증권 20200515001789 consolidated table 30): '전기말공정가치 | 전분기배당금' - only the glued dividend column
# was stored, because '배당' is in neither word list. '전기' also means electricity, but '전기배당' does not. '총포괄이익' is the
# other spelling of the listed '총포괄손익'. NOT added: '전분기인식보상원가' - in the stock option cost tables it is the CURRENT
# cost (누적 + 전분기인식 + 잔여 = 예상 총원가, 20241114002259 table 67). Column paths only: a ROW '전기배당금' is no period banner.
_R490_GLUED_COLUMN_WORDS = True
_R490_SEG = re.compile(r"^(?:(?:전전?기|직전기)배당|전전?(?:분기|반기)(?:배당|총포괄이익))")


# R417-c (2026-12-12): '전기말/당기초' is ONE balance printed as the prior period's end and the current period's
# opening ('전기말/당기초 | 취득원가 | ...'); its amounts are the current period's opening balance, so the leading
# prior word must not make the block prior. Only the closing-word + '/' + current-opening shape counts.
_ROLLOVER_SEG = re.compile(r"^(?:전기말|전분기말|전반기말)\s*[/·,]\s*(?:당기초|당분기초|당반기초)")


# R411-i: lead segments that are a profit-or-loss CATEGORY (not a period) and the exact prior-period words that follow them
_R411I_CATEGORY_LEAD = True
_CAT_LEAD = re.compile(r"^당(?:기|분기|반기)손익|^당기말비용으로인식|^당기:\d")
_PRIOR_WORD_SEG = re.compile(r"^(?:전전?기|전분기|전반기|직전기)(?:말|초)?(?:\(.*\)|\*+\d*)?[:;]?$")


# R437 (2026-12-19, batch 415 / 효성 20210311001090): DART prints the period of a sibling table as a bracketed caption
# ('<전기>', '<전기말>', '[전기]', '(전기)'). The '>' that closes the bracket is also the path separator, so the first path
# segment read '<전기' and no period word matched: 334,042 rows of 1,009 filings kept their prior-period columns. The
# bracket characters around a segment are dropped before the period word is looked for.
_R437_BRACKETED_PERIOD = True
_SEG_BRACKETS = re.compile(r"^[<\[（(「『]+|[\]）)」』]+$")


# R462 (2026-12-28, 일양약품 20230316000222 separate table 127): the period is printed as a fiscal term with the word in brackets inside it
# ('제 51(전) 기', '제 49(전) 기말', '제 21(전) 기 3분기', '제 14기(전)기', '(전) 1분기'). No segment started with a period word, so the prior
# column was stored. The segment must START with the term, and must not name the current period as well ('제9(당)기 : … 제8(전)기 : …').
_R462_TERM_PERIOD = True
_TERM_HEAD = r"^(?:제?\d{1,3}기?\((?:%s)(?:기|분기|반기)?(?:말|초)?\)|\((?:%s)\)(?=\d분기|반기|분기|기))"
_PRIOR_TERM_SEG = re.compile(_TERM_HEAD % ("전[전분반]?", "전전?") + r"(?!.*\(당)")          # '제 31(전분)기' too
_CUR_TERM_SEG = re.compile(_TERM_HEAD % ("당[분반]?", "당") + r"(?!.*\(전)")


def names_current_term(text: str | None) -> bool:
    """R462 - True when a path segment starts with a current-period fiscal term ('제 52(당) 기')."""
    return _R462_TERM_PERIOD and any(_CUR_TERM_SEG.match(_SEG_BRACKETS_OPEN.sub("", s)) for s in _segments(text))


_SEG_BRACKETS_OPEN = re.compile(r"^[<\[「『]+")


# A company prints its CURRENT column as '(전)' now and then ('제 41(전)분기 | 제 40(전)분기', 20140515000835 separate table 126). A prior term
# whose number is not below the filing's own current number, in a table without a '(당)' column, is therefore not read: the column stays
# loaded as before. With a '(당)' column beside it only the number is misprinted ('제 34(당) 분기 | 제 34(전) 기') and the word decides.
_TERM_NO = re.compile(r"^\D{0,2}(\d{1,3})")


def _term_no(seg: str) -> int | None:
    m = _TERM_NO.match(seg) if not seg.startswith("(") else None
    return int(m.group(1)) if m else None


def current_term_no(tables) -> int | None:
    """R462 - the filing's current term number: the one most tables print with '(당)'. `tables` = one iterable of texts per table."""
    count: dict = {}
    for labels in tables:
        for no in {_term_no(_SEG_BRACKETS_OPEN.sub("", s)) for l in labels for s in _segments(l)
                   if _CUR_TERM_SEG.match(_SEG_BRACKETS_OPEN.sub("", s))} - {None}:
            count[no] = count.get(no, 0) + 1
    return max(count, key=lambda k: (count[k], k)) if count else None


# R503 (2026-12-31, 20190814001698 separate table 14): one table of the filing misprints the current term ('제24(당)기' in a 25th-term
# half-year report), so the inferred current number is 24. A table that prints '<제25(당)반기말>' rows / '<제24(전)기말>' rows names its
# current term only in a banner ROW, never in a column path: the R462 guard applied and the prior block was loaded as current.
_R503_CURRENT_TERM_BANNER_LIFTS_GUARD = True


def is_current_term_banner_row(grid_row) -> bool:
    """R503 - a grid row whose only printed cell is its leading cell and that cell starts with a current fiscal term."""
    cells = list(grid_row or ())
    if not _R503_CURRENT_TERM_BANNER_LIFTS_GUARD or not cells:
        return False
    printed = [c for c in cells if not c.inherited and (c.text or "").strip()]
    if len(printed) != 1 or printed[0] is not cells[0]:
        return False
    return names_current_term(re.sub(r"\s+", "", printed[0].text))


def term_guard(labels, current_no: int | None) -> int | None:
    """R462 - the `unread_from` of `period_rank` for one table: `current_no`, or None when a column names the current term."""
    return None if current_no is None or any(names_current_term(l) for l in labels) else current_no


def _prior_term_at(segs, unread_from: int | None = None) -> int | None:
    """R462 - index of the segment that names the prior period by a fiscal term, None when there is none or a current term comes
    first. A current term is not read as 0: the words after it decide as before ('제 52(당) 기>전기초' stays prior), so no
    column that was left out comes back."""
    if not _R462_TERM_PERIOD:
        return None
    for i, seg in enumerate(segs):
        s = _SEG_BRACKETS_OPEN.sub("", seg)
        if _CUR_TERM_SEG.match(s):
            return None
        if _PRIOR_TERM_SEG.match(s) and (unread_from is None or (_term_no(s) or 0) < unread_from):
            return i
    return None


def period_rank(col_label: str | None, unread_from: int | None = None):
    """0 = current, 1 = prior, None = no period word. The first period word or fiscal term (R462) of the '>' path wins:
    '제5(전)기>당기손익 중 지분 해당액' is prior, '당기>제5(전)기' current."""
    segs = list(_segments(col_label))
    at = _prior_term_at(segs, unread_from)
    if at is None:
        return _word_rank(segs)
    rank = _word_rank(segs[:at])
    return 1 if rank is None else rank


def _word_rank(segs):
    if _R437_BRACKETED_PERIOD:
        # only a bracketed PRIOR word is read: a '<당기>' caption can head a table that prints both periods ('당기 | 전기'),
        # so it must not make the later '전기' column current (the first period word of the path decides)
        unwrapped = []
        for seg in segs:
            t = _SEG_BRACKETS.sub("", seg)
            if t and t != seg and _CUR_SEG.match(t):
                continue
            if t:
                unwrapped.append(t)
        segs = unwrapped
    for i, seg in enumerate(segs):
        if _R417C_ROLLOVER and _ROLLOVER_SEG.match(seg):
            return 0
        if _R411K_LEAD and _FVTPL_FIN_LEAD.match(seg):
            continue                    # R411-k: '당기손익금융…' names a category, not a period
        if _R411K_LEAD and _COST_LEAD.match(seg) and any(_PRIOR_WORD_SEG.match(t) for t in segs[i + 1:]):
            return 1
        if _R438_NUMBERED_QUARTER:
            if _CUR_NUMQ_SEG.match(seg):
                return 0
            if _PRIOR_NUMQ_SEG.match(seg):
                return 1
        if _CUR_SEG.match(seg):
            # R411-i: a profit-or-loss CATEGORY lead ('당기손익>전기', '당기손익에 대한 영향>전기말') is no period; a later
            # segment that is exactly a prior-period word names the column. An exact period lead ('당분기말>합계>전기말',
            # a swallowed body banner) or '당기 변동액>…>전기초:' stays current.
            if _R411I_CATEGORY_LEAD and _CAT_LEAD.match(re.sub(r"\s+", "", seg)) and any(
                    _PRIOR_WORD_SEG.match(re.sub(r"\s+", "", t)) for t in segs[i + 1:]):
                return 1
            return 0
        if _PRIOR_SEG.match(seg) or (_R490_GLUED_COLUMN_WORDS and _R490_SEG.match(seg)):
            return 1
    return None


_BANNER_MAX_LEN = 14
_R431_QUALIFIED_BANNER = True
_R423_BANNER_NO_FIGURES = True
_FIGURE_IN_TEXT = re.compile(r"\d[\d,.]*(?:원|%|주|천원|백만원)")
# R423-b: a per-share line ('전기 : 주당 0.0390036') or any line with a decimal figure is no period banner either
_R423B_PER_SHARE_LINE = True
_PER_SHARE_OR_DECIMAL = re.compile(r"주당|\d\.\d")
# R474 (2026-12-28, 유니셈 20160330001112 separate table 131): a dividend line of a disposition statement that prints no number
# ('전기 : -원 ( -%)', '전기: -') or whose unit sits only in the bracket R431 strips ('전기 : 200(40%)') is no period banner.
# Read as a prior banner it dropped the CURRENT '차기이월미처분이익잉여금' / closing balance below it. The text must print, after
# the period word, a figure or its dash followed by a unit, or a colon followed by one. Only a PRIOR reading is withdrawn.
_R474_DIVIDEND_LINE_IS_NO_PRIOR_BANNER = True
_DIVIDEND_FIGURE = re.compile(r"(?:[-－–—]|\d[\d,]*)(?:원|%)(?![가-힣])|[:：](?:[-－–—]|\d)")


# R475 (2026-12-28, 유수홀딩스 20160816002076 separate table 4): inside each period block a table prints the sub-headings '당기손익' and
# '포괄손익' over the full width. The '당기손익' row under '<제 78(전) 기 반기>' was read as a CURRENT banner, so the prior block was
# loaded. An amount-free row that is only the name of a profit-or-loss item (optionally with a bracketed or starred footnote) is no
# period banner. Only a CURRENT reading is withdrawn.
_R475_ITEM_HEADING_IS_NO_CURRENT_BANNER = True
_ITEM_HEADING = re.compile(r"^당(?:기|[1-4]?분기|반기)(?:순손익|순이익|순손실|(?:총)?포괄(?:손익|이익|손실)|손익)(?:\([^()]*\)|\*+\d*)*$")


def body_period_banner(label: str | None, amounts) -> int | None:
    """R417 - 0/1 when a body row is a period banner ('전기말:', '당기말', '전분기:'): a short row that is
    only a period word and prints no amount. Anything else (a row with a value, a longer text) is None."""
    if any((a or "").strip() for a in (amounts or ())):
        return None
    text = re.sub(r"\s+", "", (label or "")).rstrip(":：")
    if _R474_DIVIDEND_LINE_IS_NO_PRIOR_BANNER and _DIVIDEND_FIGURE.search(text) and period_rank(text) == 1:
        return None             # R474
    if _R475_ITEM_HEADING_IS_NO_CURRENT_BANNER and _ITEM_HEADING.match(text):
        return None             # R475
    if _R490_GLUED_COLUMN_WORDS and _R490_SEG.match(text):
        return None             # R490 names columns only
    if _R431_QUALIFIED_BANNER:
        # R431: a printed qualifier in brackets ('전기말 (감사받지 아니한 재무제표)', '전기초 (감사받지 아니한 재무제표)') does not make the
        # banner a text line: the period word before it decides (the machine reads the same, mn53)
        base = re.sub(r"\([^()]*\)$", "", text)
        if base and base != text and len(base) <= _BANNER_MAX_LEN:
            text = base
    if not text or len(text) > _BANNER_MAX_LEN:
        return None
    if _R423_BANNER_NO_FIGURES and _FIGURE_IN_TEXT.search(text):
        return None             # R423: '전기 3,300원(66%)' (a line of a dividend label stack) is no period banner
    if _R423B_PER_SHARE_LINE and _PER_SHARE_OR_DECIMAL.search(text):
        return None             # R423-b: '전기 : 주당 0.0390036' prints a per-share figure, it is a text line
    return period_rank(text)


def header_tail_is_period_banner(grid_row) -> bool:
    """R417-c - True when a grid row is a period banner that the header split swallowed: its first cell is a
    banner word ('전기초', '전기말/당기초') and every other cell is blank."""
    cells = [(getattr(c, "text", "") or "").strip() for c in (grid_row or ())]
    if len(cells) < 2 or not cells[0] or any(cells[1:]):
        return False
    # only a PRIOR banner: a current banner swallowed by the header leaves the rows below it current anyway, and moving
    # it would shift row_order / relabel every such table for nothing
    return body_period_banner(cells[0], ()) == 1


# R457 (2026-12-27, 엠브레인 20220512000954 consolidated table 14): the first banner of a two-period table is ONE cell over the full table
# width ('전기' COLSPAN=7). The header split takes it as a header level, so every column path ends in '>전기', also below the later '당분기'
# banner row. The banner names the rows up to the next banner only, it is no part of the column.
_R457_FULL_WIDTH_BANNER_IS_NO_COLUMN = True


def is_full_width_prior_banner(grid_row, width: int) -> bool:
    """R457 - True for a grid row that is one printed cell over the whole table width holding only a prior-period banner word."""
    cells = list(grid_row or ())
    if not _R457_FULL_WIDTH_BANNER_IS_NO_COLUMN or not cells or any(c.inherited for c in cells):
        return False
    first, rest = cells[0], cells[1:]
    return (first.colspan >= width > 1 and not rest
            and body_period_banner(first.text, ()) == 1)


# R467 (2026-12-28, 지누스 20200814001876 separate table 34): under a '당반기' column header the table prints a full-width '전기말' row
# (cost / accumulated amortisation at the prior period's end), then the '당반기' banner and the current movements. The header split takes
# '전기말' as a header level, and every column path starts with the current word, so the prior block was loaded as current. The swallowed
# word is the banner in force until the first current banner row (R411-c).
_R467_SWALLOWED_PRIOR_BANNER_OPENS_BLOCK = True


# R488-b (2026-12-30, 서원 20241114000798 separate table 13): the column header is followed by a full-width '당분기말:' row, item rows that print
# no amount, then the full-width '전기말:' row and the prior amounts. The header split takes everything down to '전기말:' as header levels, so
# the paths read '유동자산>당분기말:>전기말:' and the prior rows were loaded as current. The empty current block above proves that '전기말:' is
# the second block of the table: it stays in force to the next current banner, or to the end of the table when there is none.
_R488B_EMPTY_CURRENT_BLOCK = True


def _empty_current_block_above(rows, width: int) -> bool:
    """R488-b - True when a full-width current-period banner stands below the column header row (a row of two or more cells). A '당기' line
    ABOVE the column header is a title of the whole table and proves nothing."""
    if not _R488B_EMPTY_CURRENT_BLOCK:
        return False
    seen_columns = False
    for r in rows:
        own = [c for c in r if not c.inherited]
        if seen_columns and len(own) == 1 and own[0].colspan >= width > 1 and body_period_banner(own[0].text, ()) == 0:
            return True
        seen_columns = seen_columns or len(own) > 1
    return False


def swallowed_prior_banner(header_rows, width: int, body_rows) -> str | None:
    """R467 - the full-width prior-period word the header split swallowed, when a current banner row follows in the body.
    `header_rows` = the grid rows of the header, `body_rows` = the extracted rows (account_name, raw_amounts). None otherwise: with
    no current banner nothing says where the prior block ends."""
    if not _R467_SWALLOWED_PRIOR_BANNER_OPENS_BLOCK:
        return None
    header_rows = list(header_rows)
    at = next((i for i in reversed(range(len(header_rows))) if is_full_width_prior_banner(header_rows[i], width)), None)
    if at is None:
        return None
    word = header_rows[at][0].text
    if _empty_current_block_above(header_rows[:at], width):
        return word                                     # R488-b
    ends = any(body_period_banner(r.account_name, r.raw_amounts) == 0
               or prior_ending_banner(r.account_name, r.raw_amounts) is not None
               for r in body_rows if r.account_name)
    if ends:
        return word
    return word if _closing_bracketed_prior_block(header_rows, at, body_rows) else None


# R494 (2026-12-30, 상상인 20250318000765 separate table 88): a table repeats only the prior block of the table above it:
# column header ('당 기 | 미 래' splits the effect, it is no period of the rows), then the full-width '<전 기>' row, then the amounts. No
# current banner follows, so R467 ignored the row and the path '...>당 기><전 기>' read as current. A BRACKETED prior word printed as
# the last row under a column header is a block title: it holds to the end of the table. Any body row that names the current period
# withdraws the reading.
_R494_CLOSING_BRACKETED_PRIOR_BLOCK = True
_BRACKETED_WORD = re.compile(r"^\s*(?:<[^<>]+>|\([^()]+\)|\[[^\[\]]+\])\s*$")
_CURRENT_ROW_LEAD = re.compile(r"^[<(\[]?당(?:기(?!손익)|[1-4]?분기|반기)")


def _closing_bracketed_prior_block(header_rows, at: int, body_rows) -> bool:
    """R494 - `header_rows[at]` is a full-width prior word (is_full_width_prior_banner). True when it is a bracketed title closing
    the header, below a row of two or more printed cells, and no body row names the current period."""
    if not _R494_CLOSING_BRACKETED_PRIOR_BLOCK or at != len(header_rows) - 1:
        return False
    if not _BRACKETED_WORD.match(header_rows[at][0].text):
        return False
    if not any(len([c for c in r if not c.inherited]) > 1 for r in header_rows[:at]):
        return False
    return not any(_CURRENT_ROW_LEAD.match(re.sub(r"\s+", "", r.account_name or "")) for r in body_rows)


_R417D_PRIOR_COLUMN_KEEPS = True
_BARE_PRIOR_LEAD = re.compile(r"^(?:전전?기|전분기|전반기|직전기)(?:말|초)?$")


def _header_leads_with_prior_word(header_label: str | None) -> bool:
    """The FIRST path segment is a bare prior-period word without a colon ('전기', '전기말'): a real column header.
    '전기초:' (a colon) is a body banner row the header split swallowed - the rows below a later '당기말:' banner
    are current rows, so it must not make them prior."""
    segs = list(_segments(header_label))
    return bool(segs) and bool(_BARE_PRIOR_LEAD.match(re.sub(r"\s+", "", segs[0])))


# R469 (2026-12-28, SK바이오팜 20210316000773 consolidated table 37): under a group header ('Kinisi Therapeutics Limited') the table
# prints '당기말 | 전기말', then full-width banners '당기말:' / '당기:' in the body. R417-d keeps a prior column only when the word is the
# FIRST path segment, so below '당기:' the '…>전기말>…' column was made current. The pair of columns under one parent proves that the
# word is a printed column header, not a swallowed banner.
_R469_PAIRED_PRIOR_COLUMN_KEEPS = True
_BARE_CURRENT_WORD = re.compile(r"^(?:당기|당분기|당반기)(?:말|초)?$")


def paired_prior_column(header_label: str | None, sibling_labels) -> bool:
    """R469 - True when the column's first period word is a bare prior word and another column of the table prints a bare current
    word at the same position under the same parent path ('X>당기말' beside 'X>전기말')."""
    if not _R469_PAIRED_PRIOR_COLUMN_KEEPS:
        return False

    def split(label):
        segs = [re.sub(r"\s+", "", s) for s in _segments(label)]
        at = next((i for i, s in enumerate(segs) if _word_rank([s]) is not None), None)
        return (None, None) if at is None else (segs[:at], segs[at])

    parent, word = split(header_label)
    if word is None or not _BARE_PRIOR_LEAD.match(word):
        return False
    return any(p == parent and w is not None and _BARE_CURRENT_WORD.match(w)
               for p, w in (split(l) for l in sibling_labels))


# R472 (2026-12-28, 신원 20230515000851 consolidated table 42): the same pair printed as fiscal terms ('제 51(당) 기 1분기 | 제 50(전) 기'),
# then an amount-free item row in the body ('당기변동액', '당기손익에 포함된 손익', '당기 취득 자기주식수') that R417 reads as a current
# banner. R417-d / R469 keep bare words only, so the prior-term column was made current. A sibling column that names the current
# term proves the prior term is a printed column header.
_R472_PAIRED_PRIOR_TERM_COLUMN_KEEPS = True


def paired_prior_term_column(header_label: str | None, sibling_labels) -> bool:
    """R472 - True when the column names the prior period by a fiscal term and another column of the table names the current term."""
    return (_R472_PAIRED_PRIOR_TERM_COLUMN_KEEPS and _prior_term_at(list(_segments(header_label))) is not None
            and any(names_current_term(l) for l in sibling_labels))


# R488 (2026-12-30, 조일알미늄 20220317000830 separate table 75): the group header itself is a period word ('당기말' over '채권 | 채무') and each group
# prints the pair '당기말 | 전기말' below it. `period_rank` lets the first period word of the path win, so '당기말>채권>전기말' was loaded as current.
# One label cannot tell this from an opening balance ('당기 > 전기말 | 증가 | 감소 | 당기말'), the neighbouring column can: the prior word is a
# column header of its own when the column right BEFORE it is the current half of the pair under the same parent.
_R488_PAIR_UNDER_CURRENT_HEADER = True


def _is_prior_head(seg: str) -> bool:
    return bool(_BARE_PRIOR_LEAD.match(seg) or _PRIOR_TERM_SEG.match(seg))


def _is_current_head(seg: str) -> bool:
    return bool(_BARE_CURRENT_WORD.match(seg) or _CUR_TERM_SEG.match(seg))


def prior_columns_under_current_header(col_labels) -> set:
    """R488 - column indexes whose path starts its periods with a current word but which are the prior half of a printed
    '당기말 | 전기말' pair. `col_labels` = {column index: path} of ONE table, columns without amounts included. Shared with
    `machine_note._prior_columns`.

    Not read when the table also has a bare prior group beside the current one ('당분기 > 3/4분기 | 전분기', '전분기 > …'): there the inner
    word is no period (cumulative columns, swapped header cells)."""
    if not _R488_PAIR_UNDER_CURRENT_HEADER:
        return set()
    paths: dict = {}
    for i, label in sorted((col_labels or {}).items()):
        segs: list = []
        for s in _segments(label):
            if not segs or segs[-1] != s:               # '당기말>당기말' is stored as one level
                segs.append(s)
        paths[i] = segs
    out: set = set()
    order = list(paths)
    pos = 0
    while pos < len(order):
        segs = paths[order[pos]]
        lead = next((k for k, s in enumerate(segs) if _word_rank([s]) is not None or _is_prior_head(s) or _is_current_head(s)), None)
        at = (next((k for k in range(lead + 1, len(segs)) if _is_prior_head(segs[k])), None)
              if lead is not None and not _is_prior_head(segs[lead]) and _word_rank([segs[lead]]) != 1 else None)
        if at is None:
            pos += 1
            continue
        end = pos                                        # the run of columns under this prior word
        while end < len(order) and paths[order[end]][:at + 1] == segs[:at + 1]:
            end += 1
        run, parent = order[pos:end], segs[:at]
        tails = [paths[i][at + 1:] for i in run]
        prior_group = any(len(p) > lead and p[:lead] == segs[:lead] and _is_prior_head(p[lead]) for p in paths.values())
        before = paths[order[pos - 1]] if pos else []
        if not prior_group and before[:at] == parent and (
                (len(before) > at and _is_current_head(before[at]))
                or (_is_current_head(parent[-1]) and before[at:] in tails)):
            out.update(run)
        pos = end
    return out


def banner_col_label(banner: str | None, header_label: str | None, sibling_labels=()) -> str | None:
    """R417 - the column label of a row below a body period banner. When the banner names the same period
    as the header does, the header label stands; otherwise the banner leads the path (the first period word of
    the path decides, so a prior banner makes the rows prior)."""
    if banner is None or not _R417_BODY_PERIOD_BANNER:
        return header_label
    rank = body_period_banner(banner, ())
    if rank is None or rank == period_rank(header_label):
        return header_label
    if _R417D_PRIOR_COLUMN_KEEPS and rank == 0 and period_rank(header_label) == 1 and (
            _header_leads_with_prior_word(header_label) or paired_prior_column(header_label, sibling_labels)
            or paired_prior_term_column(header_label, sibling_labels)):
        return header_label         # R417-d / R469 / R472: a column that names the prior period is not made current by a banner row
    text = " ".join(banner.split())
    return f"{text}>{header_label}" if header_label else text


def is_prior_period_label(col_label: str | None, unread_from: int | None = None) -> bool:
    return period_rank(col_label, unread_from) == 1


# R411-c (2026-12-08, user decision): a table that prints the prior period as ROWS ('당분기말' row block, then a
# '전기말' row block) keeps only the current block. The marker is the row's leading label, an exact word (so
# '전기말 잔액' is no marker); the block runs from a prior marker until the next current marker. Same words and
# same block rule as the verification side (`machine_note._prior_block_rows`, mn34).
PRIOR_ROW_MARKS = frozenset({"전기말", "전분기말", "전반기말", "전기", "전분기", "전반기", "직전기말"})
CURRENT_ROW_MARKS = frozenset({"당기말", "당분기말", "당반기말", "당기", "당분기", "당반기"})


# R411-l: the marker may be printed in brackets ('< 전기 >', '<전분기>>매출액', '(전기)'), as the machine reads it (mn55/mn61)
_R411L_BRACKETED_ROW_MARK = True


def row_marker(label: str | None) -> int | None:
    """1 = prior-period row marker, 0 = current-period row marker, None = neither."""
    # a hierarchical label carries its parents ('전기말>자산>현금및현금성자산'): the first segment is the marker
    word = re.sub(r"[\s:：]+$", "", re.sub(r"\s+", "", (label or "").split(">")[0]))
    if _R411L_BRACKETED_ROW_MARK:
        word = re.sub(r"[\s:：]+$", "", _SEG_BRACKETS.sub("", word))
    if word in PRIOR_ROW_MARKS:
        return 1
    if word in CURRENT_ROW_MARKS:
        return 0
    return None


# R452 (2026-12-26, 미스토홀딩스 20150331003731 separate table 30): a roll-forward table prints '전기말' (opens the prior block),
# its rows, then the banner '당기 변동액' and the current movements. R417 reads that banner as the current period, but the exact-word
# marker above does not, so the prior block ran on until '당기 말' and the current movements were not loaded. A CURRENT period banner
# row closes the prior block. It only closes: it never opens a block and it is not counted by the R421 movement-table test.
_R452_CURRENT_BANNER_CLOSES_BLOCK = True
BANNER_CLOSE_MARK = 2
# Only a bare period word ('당기초', '당1분기') or a period word + 변동/신규계상: '당기손익' and the like are item names, not periods.
_CLOSING_BANNER = re.compile(r"^당(?:기|분기|반기|[1-4]분기)(?:변동|신규계상|(?:말|초)?$)")


# R455 (2026-12-27, 알루코 20220318000527 consolidated table 121): a table prints '<전기>' / rows / '<당기>' / rows. '<전기>' is read as a
# period banner (R417 + R437), but `period_rank` skips a bracketed CURRENT word on purpose (a '<당기>' caption can head a table of both
# periods), so '<당기>' was no banner: '<전기>' stayed the banner to the end of the table and the current rows were dropped as prior.
_R455_BRACKETED_CURRENT_BANNER = True


def bracketed_current_banner(label: str | None, amounts) -> str | None:
    """R455 - the bare period word ('당기') of an amount-free row led by a bracketed current-period word ('<당기>', '[당기말]',
    '(당기)', '<당기> 자본금'), else None. The caller uses it only to end a prior banner; it opens nothing by itself."""
    if not _R455_BRACKETED_CURRENT_BANNER or any((a or "").strip() for a in (amounts or ())):
        return None
    first = re.sub(r"\s+", "", label or "").split(">")[0].rstrip(":：")
    word = _SEG_BRACKETS.sub("", first)
    if word == first or len(word) > _BANNER_MAX_LEN:
        return None
    word = word.rstrip(":：")
    return word if _CLOSING_BANNER.match(word) else None


# R480 (2026-12-29, JYP Ent. 20190814000760 consolidated table 50): the current block of an option exercise table opens with
# the row '당반기 | - | - | - | -'. A cell printing only a dash counts as printed text for R417, so the row was no banner and the
# '전기' banner above it ran to the end of the table: every current row was dropped as prior. An exact current-period marker row
# whose cells are all dashes ends the prior banner. It only ends one, as R455.
_R480_DASH_CURRENT_MARKER_ENDS_BANNER = True
_DASH_ONLY = re.compile(r"[\s\-‐‑‒–—―－ㅡ]*")


def dash_current_marker(label: str | None, amounts) -> str | None:
    """R480 - the word of an exact current-period marker row ('당반기') that prints only dashes, else None."""
    cells = [(a or "").strip() for a in (amounts or ())]
    if not _R480_DASH_CURRENT_MARKER_ENDS_BANNER or not any(cells) or not all(_DASH_ONLY.fullmatch(c) for c in cells):
        return None
    word = re.sub(r"\s+", "", label or "").rstrip(":：")
    return word if word in CURRENT_ROW_MARKS else None


def prior_ending_banner(label: str | None, amounts) -> str | None:
    """R455 / R462 - the current-period word of an amount-free row that ends a prior banner above it: '<당기>' or '제 52(당) 기'."""
    if not any((a or "").strip() for a in (amounts or ())):
        first = re.sub(r"\s+", "", label or "").split(">")[0].rstrip(":：")
        if len(first) <= _BANNER_MAX_LEN and names_current_term(first):
            return "당기"
    return bracketed_current_banner(label, amounts)


def banner_after_bracketed_current(word: str, banner: str | None, header_labels) -> str | None:
    """R455 - the banner in force below a '<당기>' row. It changes only when a prior period is in force: a prior banner, or a header
    whose every value column reads as prior (a '<전기>' row over the full width that the header split swallowed). With real prior
    columns next to current ones the header alone decides again (None)."""
    ranks = [period_rank(l) for l in header_labels]
    all_prior = bool(ranks) and all(r == 1 for r in ranks)
    if not all_prior and (banner is None or period_rank(banner) != 1):
        return banner
    return None if (1 in ranks and not all_prior) else word


def closes_prior_block(label: str | None, amounts) -> bool:
    """R452 - True for an amount-free banner row that opens the current period ('당기 변동액', '당분기 신규계상액', '당기초')."""
    if _R452_CURRENT_BANNER_CLOSES_BLOCK and prior_ending_banner(label, amounts):
        return True                                    # R455: '<당기초>', '[당기 변동액]'; R462: '제 52(당) 기'
    if not _R452_CURRENT_BANNER_CLOSES_BLOCK or body_period_banner(label, amounts) != 0:
        return False
    return bool(_CLOSING_BANNER.match(re.sub(r"\s+", "", label or "").rstrip(":：")))


# R453 (2026-12-26): a roll-forward table that prints two periods one under the other as BALANCE rows with amounts:
#   전기초 / movements / 전기말 / [당기초 /] movements / 당기말
# (TS트릴리온 20260814002251 consolidated table 109, F&F홀딩스 20160330001659 consolidated table 53). '전기초' was no marker, so the prior
# movements were loaded, and '전기말' opened a block that only '당기말' closed, so the CURRENT movements were not. The order of the
# balance rows decides: the prior opening row opens the prior block, the current opening row closes it, and with no current
# opening row the prior end row is the only prior row left (the movements under it lead to '당기말').
_R453_BALANCE_ROWS = True
PRIOR_OPEN, PRIOR_END, CURRENT_OPEN, CURRENT_END = "prior_open", "prior_end", "current_open", "current_end"
BLOCK_OPEN, BLOCK_CLOSE, BLOCK_ONLY_ROW = "open", "close", "only"
_DATE_TEXT = re.compile(r"(?:19|20)\d\d[.\-/년]\d{1,2}[.\-/월]\d{1,2}[일.]?")
_ROLLOVER_BALANCE = re.compile(r"^전(?:기|분기|반기)말[(/·,]당(?:기|분기|반기)초\)?$")
# R456 (2026-12-27, 와이지엔터테인먼트 20210817001642 consolidated table 156): a period column next to the balance word joins the label
# as '전기초>2020.01.01~2020.06.30'. Taking the two dates out leaves a segment of range punctuation only, which is no label part.
_R456_DATE_RANGE_SEGMENT = True
_RANGE_ONLY = re.compile(r"[()（）\[\]]*[~∼〜～\-–—][()（）\[\]]*")
# R470 (2026-12-28, 디모아 20200330003369 consolidated table 187): the date column is printed in another shape ('201801.01.',
# '18.01.01', '201.12.31'), so _DATE_TEXT left it in the label and '전기초' was no balance row. A segment that is ONE date-like
# token (6~9 digits, two or more date separators, no range mark) is no label part either.
_R470_ODD_DATE_SEGMENT = True
_ODD_DATE = re.compile(r"\d+(?:[.\-/]\d+){2,}\.?|\d+[.\-/]\d+\.")


# R486 (2026-12-30, 한화손해보험 20180402004183 tables 273 / 287): the end date of the range is printed without its year
# ('전기초>2016.01.01~12.31'), so R456 left '~12.31' in the label. A segment that is exactly such a range is no label part.
_R486_SHORT_END_DATE_RANGE = True
_SHORT_END_RANGE = re.compile(r"[(（\[]?" + _DATE_TEXT.pattern + r"[~∼〜～\-–—]\d{1,2}[.\-/월]\d{1,2}[일.]?[)）\]]?")


def _is_odd_date(segment: str) -> bool:
    return bool(_ODD_DATE.fullmatch(segment)) and 6 <= sum(ch.isdigit() for ch in segment) <= 9


_BALANCE_WORD = re.compile(
    r"^(전전?|당)(?:기|[1-4]?분기|반기)의?기?(초|말)"
    r"(?:순부채|순자산|부채|자산)?(?:의?(?:잔액|잔고|금액|순?장부금액|순?장부가액|공정가치|현재))?$")


def balance_row_kind(label: str | None) -> str | None:
    """R453 - which balance a row prints: the WHOLE label is a balance word ('전기초', '전기말 장부금액', '2014.01.01(전기초)',
    '당기말(2015.12.31)'). '전기말>취득원가' (a period block with its own item rows) and '전기초자(주)' are none."""
    segs = re.sub(r"\s+", "", label or "").split(">")
    if _R486_SHORT_END_DATE_RANGE:
        segs = segs[:1] + [s for s in segs[1:] if not _SHORT_END_RANGE.fullmatch(s)]
    segs = [_DATE_TEXT.sub("", s) for s in segs]
    segs = [s for s in (re.sub(r"\(\)|[:：;]+$", "", s) for s in segs) if s]
    if _R456_DATE_RANGE_SEGMENT:
        segs = [s for s in segs if not _RANGE_ONLY.fullmatch(s)]
    if _R470_ODD_DATE_SEGMENT:
        segs = segs[:1] + [s for s in segs[1:] if not _is_odd_date(s)]
    if len(segs) != 1:
        return None
    word = segs[0]
    if _ROLLOVER_BALANCE.match(word):
        return CURRENT_OPEN                     # R417-c: one balance, the current opening
    m = _BALANCE_WORD.match(_SEG_BRACKETS.sub("", word)) or _BALANCE_WORD.match(re.sub(r"\([^()]*\)$", "", word))
    if not m:
        return None
    if m.group(1) == "당":
        return CURRENT_OPEN if m.group(2) == "초" else CURRENT_END
    if m.group(2) == "초":
        return PRIOR_OPEN
    return PRIOR_END if m.group(1) == "전" else None      # '전전기말' is not read


def balance_block_events(seq) -> dict:
    """R453 - {key: BLOCK_OPEN | BLOCK_CLOSE | BLOCK_ONLY_ROW} for the balance rows of ONE table in row order.
    `seq` = [(key, kind, has_amount, is_exact_marker)]. A row without any printed cell is a banner (R417): it takes part in
    the order but gets no event. Shared with the verification side (`machine_note._prior_block_rows`)."""
    out: dict = {}
    if not _R453_BALANCE_ROWS:
        return out
    for i, (key, kind, has_amount, exact) in enumerate(seq):
        if not has_amount:
            # a prior end row left blank between two printed balances (전기초 10 / 전기말 / 상각 / 당기말 8) is a balance that was
            # not printed, not the banner of a prior block
            if (kind == PRIOR_END and 0 < i < len(seq) - 1 and seq[i - 1][1] == PRIOR_OPEN and seq[i - 1][2]
                    and seq[i + 1][1] == CURRENT_END and seq[i + 1][2]):
                out[key] = BLOCK_ONLY_ROW
            continue
        before = next((k for _, k, _, _ in reversed(seq[:i]) if k != kind), None)
        after = next((k for _, k, _, _ in seq[i + 1:] if k != kind), None)
        following = seq[i + 1][1] if i + 1 < len(seq) else None
        if kind == PRIOR_OPEN and after in (PRIOR_END, CURRENT_OPEN):
            out[key] = BLOCK_OPEN
        elif kind == CURRENT_OPEN and before in (PRIOR_OPEN, PRIOR_END):
            out[key] = BLOCK_CLOSE
        elif kind == PRIOR_END and before == PRIOR_OPEN:
            # nothing current follows: an exact '전기말' keeps the rows below it prior as before (R411-c)
            if following == CURRENT_END or (following in (None, PRIOR_OPEN) and not exact):
                out[key] = BLOCK_ONLY_ROW
    return out


# R453-b (2026-12-27, 삼성증권 20200330003936 consolidated table 238): the level-3 movement table of the prior period prints one more
# row under its end balance ('전기말 장부금액(수준 3)'): '전기말 현재 보유중인 자산ㆍ부채의 미실현손익의 변동액으로서 당기손익으로 인식한
# 금액'. The end balance is no exact marker, so it is BLOCK_ONLY_ROW and the block closed above that row. Only this row is read as
# prior: other rows below an only-row can be current ('2018.0.31(당분기말)', 20180515000888 consolidated table 50).
_R453B_HELD_AT_PRIOR_END = True
_HELD_AT_PRIOR_END = re.compile(r"^전(?:기|[1-4]?분기|반기)말현재보유")


def held_at_prior_end(label: str | None) -> bool:
    """R453-b - True for the row '전기말 현재 보유중인 …' (gain or loss on what was held at the prior period's end). It is prior only
    below a BLOCK_ONLY_ROW of the same table; the callers check that. Shared with `machine_note._apply_balance_rows`."""
    return _R453B_HELD_AT_PRIOR_END and bool(_HELD_AT_PRIOR_END.match(re.sub(r"\s+", "", label or "")))


# R482 (2026-12-29, JYP Ent. 20200330003245 table 135): the prior-year share table prints '2018-01-01 | 전기초' / movements /
# '2018-12-31 | 전기말' / '합계'. Behind a date column '전기말' is no exact marker (R453: BLOCK_ONLY_ROW), so the block closed
# above '합계' and the prior total was stored as a current figure. The total closes the prior table only when the table has
# nothing current: it opens with the '전기초' row and only '합계' rows follow the end balance.
_R482_PRIOR_TOTAL_CLOSES_BLOCK = True


def prior_table_totals(keys, kinds, events, labels) -> set:
    """R482 - the '합계' rows under the end balance of a table that prints the prior period only. `keys` = the row keys of ONE
    table in row order, `kinds` = {key: balance kind}, `events` = {key: R453 event}, `labels` = {key: label}."""
    if not _R482_PRIOR_TOTAL_CLOSES_BLOCK or not keys or events.get(keys[0]) != BLOCK_OPEN:
        return set()
    if any(k in (CURRENT_OPEN, CURRENT_END) for k in kinds.values()):
        return set()
    ends = [i for i, key in enumerate(keys) if events.get(key) == BLOCK_ONLY_ROW and kinds.get(key) == PRIOR_END]
    if not ends:
        return set()
    below = keys[ends[-1] + 1:]
    if not below or not all(re.sub(r"\s+", "", labels.get(key) or "").startswith("합계") for key in below):
        return set()
    return set(below)


# R512 (2027-01-01, 상상인 20220816002380 separate table 32): a movement table prints a current block and then a prior block, and
# both carry the same rows UNDER their end balance ('당반기말장부가액' / '취득원가' / '감가상각누계액' / '전기초장부가액' / ... /
# '전반기말장부가액' / '취득원가' / '감가상각누계액'). The prior end balance closes only itself (R453: BLOCK_ONLY_ROW), so the
# rows below it were stored as current figures. They are prior only when the table itself proves it: every row below the last
# prior end repeats a row printed between the current end balance and the prior opening balance.
_R512_ROWS_UNDER_PRIOR_END = True


def rows_under_prior_end(keys, kinds, markers, labels) -> set:
    """R512 - the rows below the last prior end balance that belong to the prior block. `keys` = the row keys of ONE table in
    row order, `kinds` = {key: balance kind}, `markers` = {key: row marker}, `labels` = {key: label}."""
    if not _R512_ROWS_UNDER_PRIOR_END:
        return set()
    ends = [i for i, key in enumerate(keys) if kinds.get(key) == PRIOR_END]
    if not ends:
        return set()
    end = ends[-1]
    opening = next((i for i in range(end - 1, -1, -1) if kinds.get(keys[i]) == PRIOR_OPEN), None)
    if opening is None:
        return set()
    current_end = next((i for i in range(opening - 1, -1, -1) if kinds.get(keys[i]) == CURRENT_END), None)
    if current_end is None:
        return set()
    below, above = keys[end + 1:], keys[current_end + 1:opening]
    # a value-less banner between the blocks (blank spacer row read as prior) starts the prior block: the current rows end there
    above = above[:next((i for i, k in enumerate(above) if k not in labels and markers.get(k) == 1), len(above))]
    if not below or not above:
        return set()
    if any(kinds.get(k) is not None or markers.get(k) is not None for k in below + above):
        return set()
    if any(kinds.get(k) in (CURRENT_OPEN, CURRENT_END) for k in keys[opening:end]):
        return set()
    names = {re.sub(r"\s+", "", labels.get(k) or "") for k in above} - {""}
    if not all(re.sub(r"\s+", "", labels.get(k) or "") in names for k in below):
        return set()
    return set(below)


def balance_mark(label: str | None, raw_amounts):
    """R453 - the mark the extractor hands over for a balance row, None for any other row."""
    kind = balance_row_kind(label)
    if kind is None:
        return _dated_balance_mark(label, raw_amounts)
    return kind, any((a or "").strip() for a in (raw_amounts or ())), row_marker(label) is not None


# R500 (2026-12-31, 디앤디파마텍 20260814002436 separate table 79): '일자 | 구 분 | 자본금 ...' - the row label is the date alone and the
# balance word ('전기초', '전반기말', '당기초') sits in the next cell, so no row of the table was a balance row and the prior block
# was loaded as current. The verification side reads the date column already (machine_note._balance_seq, mn83).
_R500_DATE_LABEL_BALANCE = True
_WORD_CHAR = re.compile(r"[가-힣A-Za-z]")


def _dated_balance_mark(label: str | None, raw_amounts):
    """R500 - the balance mark of a row whose label is one date and whose first value cell is the balance word. Every other
    cell must be free of words (a row with an item name of its own is no balance row). Behind a date column the word is no
    exact marker (R453: the same rule as a '2013.03.31>전기말' label)."""
    if not _R500_DATE_LABEL_BALANCE or not raw_amounts:
        return None
    if not _DATE_TEXT.fullmatch(re.sub(r"\s+|&cr;", "", label or "")):
        return None
    cells = [(a or "").replace("&cr;", "").strip() for a in raw_amounts]
    kind = balance_row_kind(cells[0])
    if kind is None or any(_WORD_CHAR.search(c) for c in cells[1:]):
        return None
    return kind, any(cells[1:]), False


# R471 (2026-12-28, 이수앱지스 20140515000758 separate table 148): the allowance table prints one row block per fiscal term as the row
# label, with no '(당)/(전)' word ('제14기 1분기>미수금' / '제13기>미수금' / '제12기>미수금'), so the older terms were stored as current.
# Only read when the table proves the terms are periods: the newest term comes first, the term right below it is printed too, and
# the two blocks repeat at least one item label. Then every older term opens a prior block ('합계' under it included).
_R471_BARE_TERM_ROW_BLOCKS = True
# R471-b: the newest term is also written '제43기분기', '제26(1분)기' or '제23(반)기말'. When it was not read, the term right
# below it looked like the newest one and stayed as current.
# R471-c: '제44(분)기' (no quarter number inside the brackets) is the same spelling.
_R471C_BARE_QUARTER_BRACKET = True
_BARE_TERM_HEAD = re.compile(r"^제(\d{1,3})(?:\([1-4]분\)|\(반\)" + (r"|\(분\)" if _R471C_BARE_QUARTER_BRACKET else "")
                             + r")?기(?:말|초|[1-4]?분기(?:말)?|반기(?:말)?)?$")
# R471-d (2027-01-01, order 0034): the same tables spell the term with more period words, a date or the period word in brackets:
# '제42기당분기', '제47기 기말', '제15기 1분기(2014년)', '제14기(2013년12월31일)', '제8(당)기말', '제44(당) 1분기말', '제20기(K-IFRS)'. One unread
# spelling left every older block of the table stored as current. After the number only period words, digits of a period and
# brackets that hold a period may follow ('제13기 정기주주총회' stays unread), and '제3분기' (a quarter, not a term) is no term.
# The table test of `term_block_marks` is unchanged.
_R471D_TERM_SPELLINGS = True
_TERM_SPELLING = re.compile(
    r"^제(\d{1,3})(?=[기당전(])(?=.*기)"
    r"(?:\((?:[\d.,~∼\-'’`/*년도월일기분반당전말초연간상하현재누적계Q]|K?-?IFRS|K-?GAAP|주)*\)"
    r"|[1-4](?:/4)?(?=분기|Q)|[기당전말초연년간상하반분누적계Q*])+$")


def bare_term_no(head: str | None, spellings: bool = True) -> int | None:
    """R471 - the fiscal-term number of a first label cell that names a term and nothing else, else None.
    `spellings` = read the R471-d spellings too."""
    word = re.sub(r"\s+|&cr;", "", head or "")
    m = _BARE_TERM_HEAD.match(word) or (_TERM_SPELLING.match(word) if spellings and _R471D_TERM_SPELLINGS else None)
    return int(m.group(1)) if m else None


def bare_term_grid_marks(header_rows, body_rows) -> list:
    """R471-c - [(row_order, 1 prior / 0 current)] of fiscal-term rows the stored lines never show: the term sits in a
    row-spanning first column, so its row prints no amount ('제43기 | 유동 :'), and the newest term's row may be swallowed
    by the header. `header_rows` = [(first cell, next cell)], `body_rows` = [(row_order, label)] of one table."""
    if not _R471C_BARE_QUARTER_BRACKET:
        return []
    seq = [(None, head, sub) for head, sub in header_rows]
    for row_order, label in body_rows:
        head, _, rest = (label or "").partition(">")
        seq.append((row_order, head, rest))
    return [(key, mark) for key, mark in term_block_marks(seq).items() if key is not None]


def term_block_marks(seq) -> dict:
    """R471 - {key: 1 prior / 0 current} of the fiscal-term rows of ONE table. `seq` = [(key, first label cell, rest of the label)]
    in row order. Empty unless the table qualifies. Shared with the verification side (`machine_note._prior_block_rows`).
    R471-d: a table that does not qualify with the wider spellings is judged by the plain ones as before, so no block that was
    left out comes back ('제 41기 당분기' / '제 39기' / '제 38기' of 20140529000267: the N-1 term is misprinted)."""
    if not _R471_BARE_TERM_ROW_BLOCKS:
        return {}
    seq = list(seq)
    return _worded_term_marks(seq) or _term_block_marks(seq, True) or _term_block_marks(seq, False)


# R471-f (2027-01-02, order 0079, TCC스틸 20190329003396 consolidated table 3): the printed term NUMBER can be wrong while the printed
# period word is right: '제 61(당) 기' / '제 60(전) 기' / ... / '제 60(당) 기' / '제 59(전) 기', '제40(당)기1분기' / '제40(전)기', '제 58당) 기'
# (lost bracket), or the term is spelled '23기(전기말)'. When EVERY fiscal-term row of the table prints 당 or 전 and the first one prints
# 당, the word alone decides and the numbers are not compared.
_R471F_PERIOD_WORD_DECIDES = True
_WORDED_TERM = re.compile(
    r"^(?=제|\d{1,3}기)제?\d{1,3}(?:기(?:말|[1-4]?분기|반기)?)?\(?(전전?|당)(?:기|[1-4]?분기|반기)?(?:말|초)?\)"
    r"(?:[기말초반분누적계1-4]|\([\d.,~년월일*주]*\)|\*)*$")
_WORDED_TERM_LIKE = re.compile(r"^제?\d{1,3}\D{0,3}[당전]")       # names a period word but is not read above


def _worded_term_marks(seq) -> dict:
    """R471-f - {key: 1 prior / 0 current} by the printed period word, empty unless every term row prints one."""
    if not _R471F_PERIOD_WORD_DECIDES:
        return {}
    marks: dict = {}
    for key, head, _ in seq:
        word = re.sub(r"\s+|&cr;", "", head or "")
        m = _WORDED_TERM.match(word)
        if m is not None:
            marks[key] = 0 if m.group(1) == "당" else 1
            if len(marks) == 1 and marks[key] == 1:        # ascending table: left as before
                return {}
        elif bare_term_no(word) is not None or _WORDED_TERM_LIKE.match(word):
            return {}
    return marks if 1 in marks.values() else {}


def _term_block_marks(seq, spellings: bool) -> dict:
    found: list = []
    words: list = []                                   # R471-e: the printed term words, parallel to `found`
    unread_current = False                             # R471-e: a current term this reader cannot read ('제 58당) 기')
    for key, head, sub in seq:
        no = bare_term_no(head, spellings)
        word = re.sub(r"\s+|&cr;", "", head or "")
        if no is not None:
            found.append((key, no, re.sub(r"\s+|&cr;", "", sub or "")))
            words.append(word)
        elif _UNREAD_CURRENT_TERM.match(word):
            unread_current = True
    if not found:
        return {}
    top = found[0][1]
    if top != max(no for _, no, _ in found):           # ascending tables are left as before
        return {}
    newest = {sub for _, no, sub in found if no == top and sub}
    before = {sub for _, no, sub in found if no == top - 1 and sub}
    if not newest & before and (unread_current or not _prints_both_period_words(found, words, top)):
        return {}
    return {key: 0 if no == top else 1 for key, no, _ in found}


# R471-e (2027-01-01, 에스엠국일 20240516000579 consolidated table 68): '제47(당) 1분기 | ... | 03월 31일' / '제46(전) 기 | ... | 12월
# 31일' print one row per term, but the balance date is part of the row label, so the two blocks share no item label and the
# prior row was stored as current. When the company prints the words itself - the first term row says '(당)' and EVERY older
# term row says '(전)' - the shared-label proof is not needed.
_R471E_PRINTED_PERIOD_WORDS = True
# a current term with a lost bracket ('제 58당) 기', 20160330002186 separate table 5) is a current row below a prior one:
# a table holding such a word is not read by R471-e
_UNREAD_CURRENT_TERM = re.compile(r"제\d{1,3}\D{0,3}당")


def _prints_both_period_words(found, words, top: int) -> bool:
    if not _R471E_PRINTED_PERIOD_WORDS or "(당" not in words[0]:
        return False
    older = [word for (_, no, _), word in zip(found, words) if no < top]
    return bool(older) and all("(전" in word for word in older)


# R476 (2026-12-29, 인포뱅크 20141128001754 consolidated table 12): the table prints its period words as a header row above each block
# ('' | 당분기말 | … | 당분기 / rows / '' | 전기말 | … | 전기 / rows). The second header row sits in the body with a blank label cell, so it was
# dropped as a spacer and the prior rows below it were stored under the '당분기말' columns. A body row whose label cell is blank, a
# header word, a year or the header's own corner text, and whose other printed cells are ALL period words, is a repeated period
# header: only prior words open a prior block (R411-c), a current word closes it. A row label ('취득시기') never counts.
_R476_REPEATED_PERIOD_HEADER = True
_HEADER_CORNER = re.compile(r"^(?:구분|과목|계정과목|항목|내역|내용|종류|회사명|회사|(?:19|20)\d\d년(?:도)?)$")


def repeated_period_header(label: str | None, cells, corner_texts=()) -> int | None:
    """R476 - 1 = the row opens a prior-period block, BANNER_CLOSE_MARK = it ends one, None = no repeated period header."""
    if not _R476_REPEATED_PERIOD_HEADER:
        return None
    printed = [c for c in (re.sub(r"\s+", "", c or "") for c in cells) if c]
    if not printed:
        return None
    word = re.sub(r"\s+", "", label or "")
    if word and not _HEADER_CORNER.match(word) and word not in {re.sub(r"\s+", "", t or "") for t in corner_texts}:
        return None
    ranks = {body_period_banner(c, ()) for c in printed}
    if None in ranks:
        return None
    return 1 if ranks == {1} else BANNER_CLOSE_MARK


# R484 (2026-12-29, 애경산업 20191114000566 consolidated table 8): a movement table of the current period opens with the value-less
# row '전기말' (the right-of-use asset did not exist yet), prints '기준서도입효과', '당기초', the movements and '당분기말'. R421
# already reads such a table as current, but the body banner (R417) took the blank '전기말' row as a prior banner, so the rows
# down to '당기초' were dropped by their column label. The opening row of an R421 movement table is no banner. Only the period END
# words qualify ('전기' can head a real prior block), and the closing row must print amounts.
_R484_MOVEMENT_OPENING_IS_NO_BANNER = True
_PRIOR_END_MARKS = frozenset({"전기말", "전분기말", "전반기말", "직전기말"})


def movement_opening_row(rows):
    """R484 - the key of the value-less '전기말' row that opens a current-period movement table, else None.
    `rows` = [(key, label, raw_amounts)] of ONE table in row order (rows with a label only)."""
    if not (_R484_MOVEMENT_OPENING_IS_NO_BANNER and _R421_MOVEMENT_TABLE_OPENING) or len(rows) <= 2:
        return None
    marked = [i for i, (_, label, _) in enumerate(rows) if row_marker(label) is not None]
    if marked != [0, len(rows) - 1]:
        return None
    (key, first, first_cells), (_, last, last_cells) = rows[0], rows[-1]
    word = re.sub(r"[\s:：]+$", "", re.sub(r"\s+", "", first or ""))
    if word not in _PRIOR_END_MARKS or any((a or "").strip() for a in (first_cells or ())):
        return None
    if row_marker(last) != 0 or not any((a or "").strip() for a in (last_cells or ())):
        return None
    return key


# R495 (2026-12-30): the period of a row is printed in a CELL beside the entity name ('태광실업(주) | 당기 | ...' /
# '(rowspan) | 전기 | ...'). That cell is in the value area, so the row label never carries the word and the prior row
# was loaded as current. A prior row is left out only when the SAME column prints a current word on a row with the SAME
# cells to its left (the same entity has a 당기 and a 전기 row); it closes and opens no block.
_R495_PERIOD_CELL_ROWS = True
PRIOR_CELL_ROW = 3
_R495_GROUPED_AMOUNT = re.compile(r"\d{1,3}(?:,\d{3})+")
# the whole cell is one period word, optionally with the quarter / half year ('당기 1분기', '전 3분기말')
_R495_TAIL = r"(?:기|분기|반기|기?[1-4]분기|기반기|[1-4]반기)(?:말)?"
_R495_CURRENT_CELL = re.compile(r"당" + _R495_TAIL)
_R495_PRIOR_CELL = re.compile(r"(?:직?전|전전)" + _R495_TAIL)


# R535 (2027-01-02, order 0081, 세진티에스 20170512002784 consolidated table 4): the period cell beside the category is a fiscal term with
# its printed period word ('매도가능금융자산' | '제 22(당)기' | '유동' ... '제 21(전)기' | '유동' | '-'). R471 reads the first label cell only, and a
# dash in the term's first row makes it no banner, so the rows of the prior term were stored as current. Such a term is a period
# cell like '당기' / '전기'. A term without the printed word ('제21기') is not read.
_R535_TERM_PERIOD_CELL = True


def _period_cell_rank(word: str) -> int | None:
    """1 = the whole cell names a prior period, 0 = the current one, None = no period cell (R495, R535)."""
    if _R495_PRIOR_CELL.fullmatch(word):
        return 1
    if _R495_CURRENT_CELL.fullmatch(word):
        return 0
    m = _WORDED_TERM.match(word) if _R535_TERM_PERIOD_CELL else None
    return None if m is None else int(m.group(1) != "당")


def period_cell_prior_rows(rows) -> dict:
    """{row index: column of the word} of the body `rows` (each a list of cell texts, one per grid column, rowspan text
    carried) that print a prior-period word in a cell. Only a column proved by one current / prior pair counts."""
    if not _R495_PERIOD_CELL_ROWS:
        return {}
    current: set = set()
    prior: list = []
    for i, row in enumerate(rows):
        cells = [re.sub(r"\s+|&cr;", "", c or "") for c in row]
        words = [re.sub(r"[:：]+$", "", c) for c in cells]
        hits = [(k, rank == 1) for k, w in enumerate(words) if (rank := _period_cell_rank(w)) is not None]
        if not hits or len({is_prior for _, is_prior in hits}) != 1:
            continue                                # a row naming both periods is a header row, not a period row
        k, is_prior = hits[0]
        left = tuple(cells[:k])
        if k == 0 or not any(left) or any(_R495_GROUPED_AMOUNT.search(c) for c in left):
            continue                                # the label cell itself is read by row_marker
        if is_prior:
            prior.append((i, (k, left)))
        else:
            current.add((k, left))
    paired = {key[0] for _, key in prior if key in current}        # columns where one entity prints both periods
    return {i: key[0] for i, key in prior if key[0] in paired}


# R501 (2026-12-31, DH오토넥스 20151112000364 separate table 83, 에코프로 20170330001241 consolidated table 200): in a table of
# '당기말' / '전기말' row pairs under a ROWSPAN name, the prior row of an entity that is new this year prints nothing. Its label is
# the period word alone ('전분기'), so R417 read the row as a prior banner and every current row of the entities below was dropped.
# It is the prior half of a pair, not a banner, when every row of the same entity prints a period word in that column. A real
# banner under a ROWSPAN group name has its item rows below it, in the same group.
_R501_BLANK_PRIOR_PAIR_ROW = True


def blank_prior_pair_rows(rows) -> set:
    """R501 - indices of the body `rows` (as in `period_cell_prior_rows`) that are the value-less prior row of a period pair."""
    if not _R501_BLANK_PRIOR_PAIR_ROW:
        return set()
    grid = [[re.sub(r"\s+|&cr;", "", c or "") for c in row] for row in rows]
    pairs: dict = {}                                    # {(column, first row, last row + 1): the run prints a value}
    out: list = []
    for i, k in period_cell_prior_rows(rows).items():
        left = grid[i][:k]

        def same(j):
            return 0 <= j < len(grid) and len(grid[j]) > k and grid[j][:k] == left

        lo, hi = i, i + 1
        while same(lo - 1):
            lo -= 1
        while same(hi):
            hi += 1
        words = [re.sub(r"[:：]+$", "", r[k]) for r in grid[lo:hi]]
        ranks = [_period_cell_rank(w) for w in words]
        if 0 not in ranks or None in ranks:
            continue
        pairs[(k, lo, hi)] = any(re.search(r"\d", c) for r in grid[lo:hi] for c in r[k + 1:])
        if not any(grid[i][k + 1:]):
            out.append((i, k))
    proved = {k for (k, _, _), printed in pairs.items() if printed}     # a pair with figures shows the column holds pairs
    return {i for i, k in out if k in proved}


# R517 (2027-01-01, 서연이화 20190401004335 separate table 65): a maturity table prints one row per period, '당기말 확정급여채무' and
# below it '전기말 확정급여채무'. The period word carries the item name, so it is no exact marker (R411-c) and the prior row was stored
# as a current figure. Such a row is prior when the WHOLE table is a comparison: every body row is '당…말 X' or '전…말 X' and each prior
# row stands below the current row of the same X. Any other row leaves the table as it was: '당기말 이연법인세부채' / '전기말
# 이연법인세부채' / '증가(감소)' is a calculation that needs the opening balance, and a table led by '전기말 X' is a movement table.
_R517_PERIOD_PAIR_TABLE = True
_R517_END_ROW = re.compile(r"(전|당)(?:기|[1-4]?분기|반기)말(.+)")
_R517_PRINTED_VALUE = re.compile(r"[(△-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?[)%]?|[-‐‑‒–—―－]+")


def period_pair_prior_rows(rows) -> set:
    """R517 - indices of the prior rows of a table made of '당…말 X' / '전…말 X' rows only. `rows` = one list of cell texts per
    source row (a dash row counts as a row). Header rows on top are skipped: they print no amount and no dash.
    Shared with the verification side."""
    if not _R517_PERIOD_PAIR_TABLE:
        return set()
    current: set = set()
    prior: set = set()
    for i, row in enumerate(rows):
        cells = [re.sub(r"\s+|&cr;", "", c or "") for c in row]
        label = next((c for c in cells if c), "")
        if not label:
            continue
        m = _R517_END_ROW.fullmatch(label)
        if m is None:
            if current or prior or any(_R517_PRINTED_VALUE.fullmatch(c) for c in cells):
                return set()
            continue
        if m.group(1) == "당":
            current.add(m.group(2))
        elif m.group(2) in current:
            prior.add(i)
        else:
            return set()
    return prior


# R530 (2027-01-01, order 0064): a table closes the current figures with '당기 합계' and prints the prior total below it, alone ('당기말 계' /
# '전기말 계') or under the prior rows ('당기 합계' / '특수강' / '자동차부품' / '전기 합계'). The period word carries the total word, so it is no
# exact marker (R411-c) and no balance word (R453), and the prior figures were stored as current ones.
_R530_PERIOD_TOTAL_ROWS = True
_R530_TOTAL = r"(?:합계|총계|소계|총합계|계)(?:액|금액)?"
_R530_PERIOD_TOTAL = re.compile(
    r"[<(\[]?(전|당)(?:기|[1-4]?분기|반기)(?:말|누적)?[>)\]]?" + _R530_TOTAL + r"[>)\]]?(?:\([^()]*\))?")
_R530_BARE_TOTAL = re.compile(_R530_TOTAL + r"(?:\([^()]*\))?")
_R530_CHANGE_ROW = re.compile(r"증감|증가|감소|차이|변동|차액")


def _r530_item(label: str) -> str:
    """The item name without its period: '2014.1.1~3.31' and '2015.1.1~3.31', '전 2/4분기' and '당 2/4분기' are the same item."""
    return re.sub(r"\d+", "#", re.sub(r"^전(?=\d|기|분기|반기)", "당", label))


def period_total_prior_rows(rows) -> set:
    """R530 - indices of the prior rows told by a prior total row ('전기 합계'). `rows` = one list of cell texts per source row (header
    rows may be included). Three printed shapes, nothing else:
      (a) the prior total right below the current total or a bare '합계': that row only;
      (b) rows between '당기 합계' and '전기 합계': the whole lower block, when at least half of its items are printed above '당기 합계'
          too or name a prior fiscal term themselves ('<제21(전)기>'); an item only the prior period had is no objection;
      (c) a table of such total rows only, in any order.
    A change row ('증감') right below the prior total makes the table a calculation: nothing is taken out.
    Shared with the verification side."""
    if not _R530_PERIOD_TOTAL_ROWS:
        return set()
    seq = []                                                # (index, label, 1 prior total / 0 current total / None)
    for i, row in enumerate(rows):
        cells = [re.sub(r"\s+|&cr;", "", c or "") for c in row]
        label = next((c for c in cells if c), "")
        if not label or (_DASH_ONLY.fullmatch(label)):
            continue
        m = _R530_PERIOD_TOTAL.fullmatch(label)
        printed = any(_R517_PRINTED_VALUE.fullmatch(c) for c in cells)
        if m is not None:                                   # a total row may print two stacked amounts in one cell
            printed = printed or any(c != label and re.search(r"\d", c) for c in cells)
        seq.append((i, label, None if m is None or not printed else int(m.group(1) == "전"), printed))
    if not any(kind == 1 for _, _, kind, _ in seq):
        return set()
    out: set = set()
    body = [kind for _, _, kind, printed in seq if printed]
    totals_only = None not in body and 0 in body
    for at, (i, _, kind, _) in enumerate(seq):
        if kind != 1:
            continue
        if at + 1 < len(seq) and _R530_CHANGE_ROW.search(seq[at + 1][1]):
            continue
        if totals_only:                                                                         # (c)
            out.add(i)
            continue
        if at == 0:
            continue
        if seq[at - 1][2] == 0 or (seq[at - 1][3] and _R530_BARE_TOTAL.fullmatch(seq[at - 1][1])):      # (a)
            out.add(i)
            continue
        start = next((j for j in range(at - 1, -1, -1) if seq[j][2] is not None), None)         # (b)
        if start is None or seq[start][2] != 0:
            continue
        above = {_r530_item(label) for _, label, _, _ in seq[:start]}
        between = seq[start + 1:at]
        if 2 * sum(_r530_item(label) in above or period_rank(label) == 1 for _, label, _, _ in between) >= len(between):
            out.update(j for j, _, _, _ in between)
            out.add(i)
    return out


def prior_row_block_keys(lines, marks=None) -> set:
    """{(basis, table_seq, row_order)} of the note rows inside a prior-period row block (R411-c/d).

    R411-d (2026-12-08): the marker row of a block often prints no amount ('전반기 | 기초 | 보험계약자산 | - | -'),
    so it has no line. The extractor hands those markers over as `lines.note_row_marks` (or `marks`)."""
    if not (_R411_NOTE_SCOPE and _R411C_PRIOR_ROW_BLOCKS):
        return set()
    if marks is None:
        marks = getattr(lines, "note_row_marks", None) if _R411D_MARKER_ROWS else None
    marker: dict = {}
    held: set = set()                                  # R453-b
    terms: dict = {}                                   # R471: {table: [(key, first label, rest)]}
    labels: dict = {}                                  # R482
    for l in lines:
        if getattr(l, "statement", None) != "note" or getattr(l, "row_order", None) is None:
            continue
        key = (l.basis, l.table_seq, l.row_order)
        if key not in marker:
            labels[key] = getattr(l, "label_raw", None)
            marker[key] = row_marker(getattr(l, "label_raw", None))
            head, _, rest = (getattr(l, "label_raw", None) or "").partition(">")
            terms.setdefault(key[:2], []).append((key, head, rest))
            if held_at_prior_end(getattr(l, "label_raw", None)):
                held.add(key)
    for seq in terms.values():
        for key, m in term_block_marks(sorted(seq, key=lambda s: s[0][2])).items():
            if marker[key] is None:
                marker[key] = m
    balance: dict = {}
    cell_rows: set = set()                             # R495: single prior rows, no block
    for b, t, r, m in (marks or ()):
        if m == PRIOR_CELL_ROW:
            cell_rows.add((b, t, r))
            continue
        if isinstance(m, tuple):                       # R453: a balance row (kind, has_amount, is_exact_marker)
            balance.setdefault((b, t), []).append(((b, t, r), *m))
            continue
        if (b, t, r) not in marker or marker[(b, t, r)] is None:
            marker[(b, t, r)] = m
    out: set = set()
    state: dict = {}
    ordered = sorted(marker, key=lambda k: (str(k[0]), k[1] if k[1] is not None else -1, k[2]))
    # R421: a table that opens with a prior marker ('전기말') and closes with a current marker ('당분기말') as its
    # LAST row is a movement table of the current period (대손충당금 변동내역: 전기말 / 기초 / 손상차손 / ... / 당분기말);
    # the rows between are current-period movements, only the marker row itself is prior.
    movement: dict = {}
    if _R421_MOVEMENT_TABLE_OPENING:
        by_tab: dict = {}
        for key in ordered:
            by_tab.setdefault((key[0], key[1]), []).append(key)
        for tab, keys in by_tab.items():
            marked = [k for k in keys if marker[k] is not None and marker[k] != BANNER_CLOSE_MARK]
            if (len(marked) == 2 and marker[marked[0]] == 1 and marker[marked[1]] == 0
                    and marked[0] == keys[0] and marked[1] == keys[-1] and len(keys) > 2):
                movement[tab] = marked[0]
    for key in cell_rows:                              # R495: its own '전분기' label opens no block over the next entity
        if key in marker:
            marker[key] = None
    events: dict = {}
    for tab, seq in balance.items():
        if tab not in movement:
            events.update(balance_block_events(sorted(seq, key=lambda s: s[0][2])))
    if events:                                         # a balance row of dashes has no line, its event still counts
        ordered = sorted(set(ordered) | set(events), key=lambda k: (str(k[0]), k[1] if k[1] is not None else -1, k[2]))
    after_only: dict = {}                              # R453-b: the last period row above was a BLOCK_ONLY_ROW
    for key in ordered:
        tab = (key[0], key[1])
        m = marker.get(key)
        if m is not None:
            state[tab] = m == 1
            after_only[tab] = False
        event = events.get(key)                        # R453
        if event is not None:
            state[tab] = event == BLOCK_OPEN
            after_only[tab] = event == BLOCK_ONLY_ROW
            if event == BLOCK_ONLY_ROW:
                out.add(key)
                continue
        if tab in movement:
            if key == movement[tab]:
                out.add(key)
            continue
        if state.get(tab) or (after_only.get(tab) and key in held):
            out.add(key)
    for tab, seq in balance.items():                   # R482
        keys = [k for k in ordered if (k[0], k[1]) == tab]
        kinds = {s[0]: s[1] for s in seq}
        out |= prior_table_totals(keys, kinds, events, labels)
        if tab not in movement:
            out |= rows_under_prior_end(keys, kinds, marker, labels)      # R512
    return out | cell_rows


def _term_guards(lines) -> dict:
    """R462 - {(basis, table_seq): unread_from} of the tables that print no '(당)' column, from the unfiltered note rows."""
    labels: dict = {}
    for l in lines:
        if l.statement == "note":
            labels.setdefault((l.basis, l.table_seq), set()).add(l.col_label)
    no = current_term_no(labels.values())
    named = getattr(lines, "note_current_term_tables", None) or ()          # R503
    guards = {key: term_guard(ls, no) for key, ls in labels.items() if key not in named}
    return {key: g for key, g in guards.items() if g is not None}


def note_line_excluded(line, lines=None) -> bool:
    """True when a note row (ReportLineRow-like: statement, col_label, section_path) is not loaded. `lines` = the list the row is in:
    it carries the R462 guards found before the prior columns were cut."""
    if not _R411_NOTE_SCOPE or getattr(line, "statement", None) != "note":
        return False
    guard = (getattr(lines, "note_term_guards", None) or {}).get((getattr(line, "basis", None), getattr(line, "table_seq", None)))
    if _R411_PRIOR_COLUMNS and is_prior_period_label(getattr(line, "col_label", None), guard):
        return True
    if _R411_POLICY_NOTES and is_accounting_policy_title(getattr(line, "section_path", None)):
        return True
    return False


def filter_note_lines(lines):
    """`lines` without the excluded note rows. Body rows are never touched."""
    return [l for l in lines if not note_line_excluded(l, lines)]


def scope_extracted_lines(lines) -> int:
    """In place, for the list `extract_report_lines` returns (it also carries `.note_fx`, which is
    cut with it: a foreign-currency amount in a prior-period column or in a policy table is not kept).
    Returns the number of note rows removed."""
    if not _R411_NOTE_SCOPE:
        return 0
    prior_cols: set = set()
    policy_tables: set = set()
    drop = 0
    kept = []
    prior_rows = prior_row_block_keys(lines)
    guards = _term_guards(lines)                       # R462
    paired = getattr(lines, "note_prior_columns", None) or ()        # R488
    if hasattr(lines, "note_term_guards"):
        lines.note_term_guards = guards
    for l in lines:
        if l.statement != "note":
            kept.append(l)
            continue
        if prior_rows and (l.basis, l.table_seq, getattr(l, "row_order", None)) in prior_rows:
            drop += 1                      # R411-c: prior-period row block
            continue
        if _R411_POLICY_NOTES and is_accounting_policy_title(l.section_path):
            policy_tables.add((l.basis, l.table_seq))
            drop += 1
            continue
        if _R411_PRIOR_COLUMNS and ((l.basis, l.table_seq, l.col_index) in paired
                                    or is_prior_period_label(l.col_label, guards.get((l.basis, l.table_seq)))):
            prior_cols.add((l.basis, l.table_seq, l.col_index))
            drop += 1
            continue
        kept.append(l)
    lines[:] = kept
    fx = getattr(lines, "note_fx", None)
    if fx:
        fx[:] = [f for f in fx
                 if (f.basis, f.table_seq) not in policy_tables
                 and (f.basis, f.table_seq, f.col_index) not in prior_cols]
    return drop
