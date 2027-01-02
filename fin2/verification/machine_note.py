"""Machine comparison of one filing's financial-statement NOTES: DART source XML vs DB note_lines.

Design: docs/plans/verification_note_biz_expansion_design_2026-10-27.md (scope 'note').

note_lines is not a grid: one row per (row_order, numeric column) holding value_won, the scale
`adecimal` and the printed text only when the number could not be read (value_raw). Blank and
dash cells are not stored. The printed number is therefore recoverable as
    printed = value_won * 10**adecimal          (adecimal <= 0: millions -> -6)
and that is what is compared with the source - a wrong unit shows up as a printed value that is
a power of ten away from the source (`unit_scale`), without trusting the parser's unit logic.

Independent of the production reader (lxml HTML parser, own span expansion, own amount reading
via machine_compare.parse_amount). Per filing:
- the source tables of the '주석' sections give, per table, the list of non-zero integer printed
  amounts in reading order (row-major) with their row label;
- the DB gives, per (basis, table_seq), the same list from note_lines ordered by (row_order,
  col_index);
- a DB table is paired with the source table of an identical amount list when there is one,
  otherwise with the best overlap of the same basis (>= MATCH_MIN, ties by order similarity);
- the two lists are aligned with difflib: 1:1 replacements are `value` findings, source-only
  amounts `missing_cell`, DB-only amounts `extra_cell`; a DB table without a counterpart is
  `extra_table`.
Zero / dash / blank cells and cells with decimals are not compared (the DB stores integers; a
decimal cell is stored in another form) - they are counted. Source numeric tables no stored table
matches are only counted (`unmatched_source_tables`).
Findings err toward "mismatch".
"""
from __future__ import annotations

import difflib
import re
from decimal import Decimal, ROUND_HALF_UP
from types import SimpleNamespace
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from fin2.verification import machine_biz as mb
from fin2.verification import machine_compare as mc
from parser.common.amount_normalizer import is_split_grouped_amount

# mn57 (2026-12-18, R433): a cell '446원/주' (own unit 원/주, 모다이노칩 20141127000528 note 29) is an amount cell for the
# 주당 label test: before, the last text cell ('1,193원/주') became the label, the per-share skip did not apply and the stored EPS
# cells were reported as missing.
# mn1 (2026-10-28): first version.
# mn2 (2026-10-28): amounts below MIN_AMOUNT (ratios, ownership %, note numbers, counts: the DB
# does not keep them as amounts) and per-share rows ('주당...') are counted, not compared; the first
# 25-filing sample showed 229 of 817 "missing cells" were such small integers.
# mn4 (2026-10-28): a merged (rowspan/colspan) amount cell is ONE amount: the source grid no longer
# repeats it in every covered cell (it doubled amounts the DB, correctly, holds once).
# mn3 (2026-10-28): a row with value_won NULL and value_raw set (non-monetary column, R160 broken
# dot cell ...) keeps the PRINTED text in value_raw: it is read with the same amount reader as the
# source cell instead of being skipped (first sample: '(29,990,471)' under a 비현금변동 column).
# mn5 (2026-10-28): the DB treats a merged cell differently from table to table (once at its origin
# in some, repeated in every covered cell in others), so the source gets both readings
# (`amounts` = merged cell once, `alt_*` = repeated) and a table matches when either does; for
# a differing table the reading with fewer findings is used.
# mn6 (2026-10-28): pairing also scores the overlap of row labels: a table with 3-4 amounts and one
# wrong value shares too little of its amounts to pair, and became an extra_table instead of a
# value finding. score = max(amount overlap, mean(amount overlap, label overlap)).
# mn7 (2026-10-28): a bare four-digit 1900-2100 ("2015", no thousands comma) is a year in a period
# header, not an amount: it made 28,196 of the 163,551 remaining "missing" cells of the note batch
# (label '구분', values 2,015 / 2,016 ...). A printed amount of that size carries its comma.
# mn8 (2026-10-29): the year rule is symmetric: a printed 1900-2100 is skipped on BOTH sides, with or
# without a thousands comma. mn7 skipped only a bare '2015' of the source, so a maturity-year column
# the DB keeps as 2016 (value_won / value_raw) became an "extra cell": extra_row went 29,949 -> 41,835
# after R290. Amounts of exactly that size are rare; a year column is not.
# mn9 (2026-10-29): a DB value_raw that prints the amount plus a tail ('258,096,615===========',
# '(5,813)========', '17,572,153USD 8,000,000') is read by its first amount, like the source side reads
# the first '&cr;' segment of such a cell. The columns whose unit is undeclared / non-monetary keep the
# printed text in value_raw with value_won NULL, and the machine called every total of such a table
# missing (about 40% of the 6,912 total-label missing_row issues left after R295).
# mn11 (2026-10-30): the SOURCE side reads a cell the way the loader does: the first amount of a cell with
# an R294 tail ('20,792,401(VND 377,357,546,463)') and a number split by white space inside one cell
# ('<SPAN>12,553,95</SPAN><SPAN>1</SPAN>'). After R294-R296 the DB holds those amounts while the source side
# read nothing, so 1,355 extra_row issues appeared with the full reload of 2026-10-30.
# mn12 (2026-10-30): a source row that packs several rows into its cells (R296: a label cell of 3+ '&cr;' lines
# and every other printing cell with the same number of lines) is read line by line, like the loader splits it;
# before, only the first line of each value cell was read and every row R296 produced was an "extra cell".
# mn13 (2026-11-01): a cell whose digits are split over several tags / lines ('<SPAN>1</SPAN>\n<SPAN>4</SPAN>\n
# <SPAN>9,810</SPAN>', 에이치케이 20161114000399 table 23) is read as the one number the loader joins it into
# (149,810). mn11 tried the joined reading only when the first-line reading failed, but `parse_amount` of
# '1\n4\n9,810' returns 1, so the machine saw a small amount and called the DB value an extra cell.
# mn14 (2026-11-02): a cell that ends in one stray dot after a full thousands grouping ('810,000.', '27,777,623.',
# 우리엔터프라이즈 20210514000339 table 71, whose row total confirms 810,000) is loaded by `parse_amount` as the
# integer, but the machine refused it, so every such DB value was reported as an extra cell (105 open issues).
# mn15 (2026-11-02): R158 reads a cell whose thousands separators were printed as dots ('8.490', '(109.886)',
# '2.939,347', '3.544.298') as the integer when another cell of the same row prints the same digits with commas
# ('8,490'). The machine saw a decimal and refused the cell, so the DB amount counted once too often as an extra
# cell (about 300 open note extra_row issues, e.g. 삼목에스폼 20221129000914 table 43, 에스티큐브 20220502000570).
# mn16 (2026-11-02): a cell printed '(-715,525)' (minus inside the brackets) is the negative amount for the loader
# (`parse_amount` -> -715,525, the column sums confirm it, 바이오니아 2019Q1 consolidated table 102) but `machine_compare` refused
# it, so about 40 DB amounts of that shape were reported as extra cells.
# mn17 (2026-11-02): the loader stores a printed decimal (1107.80, '3,671.17원') as the ROUND_HALF_UP integer in the
# row's unit (amount_normalizer), the machine reads integers only, so 82 of 130 'amount exists nowhere' extra_row
# issues (아세아시멘트 20180...: 약정환율 1107.80 -> 1,108, 싸이버원 2024Q1 table 43) were stored roundings. Such a rounded
# integer now joins the superset of source values (`alt_amounts`) only - it is never a source amount the DB must have.
# mn18 (2026-11-03): a number broken over lines by `&cr;` inside one cell ('3,252,626,&cr;975', 녹십자 2021FY
# table 105) is joined by the loader; the machine's source cell keeps the literal `&cr;` and read nothing.
# mn31 (2026-11-21, B-3): two findings the machine no longer raises.
#  (a) a cell of a source row whose own first cell is blank is no missing cell: the loader drops such a row
#      (user decision 2026-11-06 = mn24; the account name of the '기말잔액' block of a related-party table sits in
#      a value-area cell, the company name above it is inherited) and the user kept that as a LIMIT on
#      2026-11-21 (R375). mn24 skipped these rows in the superset reading only, so the primary reading still
#      reported their cells as missing again and again.
#  (b) a missing cell whose amount AND row label are both printed in another table of the same basis is a
#      table paired differently, not a missing amount (generic total labels excluded).
# mn32 (2026-12-04, R411): the loader no longer stores prior-period columns of the notes (a column whose header
# names 전기/전분기/전반기, read by `note_periods.period_rank_from_label`) or accounting-policy notes. The source
# side drops the cells of such a column too (header rows = the rows before the first amount row, joined by '>'
# per column like the loader's col_label); a policy-note table has no stored counterpart and is only counted
# (`unmatched_source_tables`), so it needs no rule here.
# mn34 (2026-12-07, approved fix of the reopened missing_row queue): four machine-side changes, no parser change.
#  (a) a source row block under a prior-period row label ('전기말' / '전분기말' / '전반기말' ... in the first cell)
#      is dropped like the prior columns of mn32 (R411: the loader stores the current period only).
#  (b) mn31 (b) compared the source label WITHOUT its innermost-segment normalisation, so an equal label in
#      another table still reported the amount as missing (612 open issues on 2026-12-07).
#  (c) a missing amount whose same-basis twin in another DB table carries a similar label (equal, contained, or
#      bigram similarity >= 0.5; generic total words excluded) is a table paired differently, not missing.
#  (d) 'A (B)' / 'A &cr;(B)' cells (two printed amounts in one cell) read the first amount on BOTH the source and the
#      DB side, because the loader stores the printed text in value_raw (the first amount is printed there).
# mn35 (2026-12-07, #259832 / #259841): a decimal cell without thousands grouping ('6928.76', '6836.3' in a
# 체결가 row of a 수량(톤) table) was not read as its rounded integer (mn17 alternative reading), so the
# table's source side had 3 of 9 values, paired at 0.42 < MATCH_MIN and became an extra_table. The DB holds the
# ROUND_HALF_UP integer (6929, 6836 ...): the machine now reads it the same way for grouped and plain decimals.
# mn36 (2026-12-07, FY2014 flood): a half-year filing of 2014 prints its note markers with the line-break
# text '&cr;' around them ('&cr;나. 연결재무제표 주석&cr;'). The marker test saw '&cr;' as text, so no note zone
# opened and every stored note table (132 in 20140829000988) was reported as an extra table. The markers are read
# without '&cr;' (the same text the loader's marker test sees).
# mn37 (2026-12-08, sample of the remaining flood issues): the prior-period row block marker of a fair-value table is
# printed as '전기 :' (colon). The block test missed it, so the prior block's amounts (230,615) were reported as
# missing cells of the current period. The loader reads the same marker with its colon ('당분기 :' / '전기 :').
# mn38 (2026-12-08, FY2014+ flood after mn34): a DB table that is a PRIOR-period table of its own (sibling table,
# header banner '전반기' over every column) has no current-period source twin, because the source side drops all of its
# cells (mn32). The pairing score (labels alone gave 0.5 = MATCH_MIN for two roll-forward tables with the same row
# labels) then paired it with the CURRENT table and reported value / extra cells. A DB table whose amounts are the
# prior-period amounts dropped from a source table (Jaccard >= 0.9) is counted (`prior_sibling_tables`), not
# compared: R411 does not load sibling prior tables yet (plan step (da)), that is a known parser gap, not a value error.
# mn43 (2026-12-17, batch#353 reopened-910 classification D): the DB labels a row by its FIRST text cell ('전환권에 관한 사항:'),
# the source side judged per-share by the LAST text cell ('1주당 전환가격(주1)') and skipped '3,726원' -> the stored 3,726 was an
# extra cell (65 issues). Amounts skipped as per-share are kept per source table; an extra DB cell equal to one is that cell.
# mn44 (same batch, C): a TWO-line stacked row whose second label line is a bracketed remark ('설비자산&cr;(국고보조금)' with
# '389,140&cr;(1,322)') is split into two rows by the loader; mn12 only read 3+ line stacks, so the second line (-1,322) was an
# extra DB cell (151 issues). Not read: 2-line stacks whose second label line is not bracketed. Measured on the 246 C/D/E
# issues: C 151 -> 55, D 67 -> 8 still reported; a 150-filing clean sample is unchanged with the rules on or off.
_MN39_OWN_GRID_MARKER = True
_MN45_TWO_LINE_ANY = True
_MN46_RATE_TAIL = True
_MN47_NEWLINE_SPLIT = True
_MN48_NUMLIKE_LINES = True
_NUMLIKE_LINE = re.compile(r"^(?:\(?-?[\d,.]+%?\)?|-)$")
_RATE_TAIL = re.compile(r"원?\s*/\s*\d*\s*[A-Za-z]{3}$")
_MN44_TWO_LINE_BRACKET = True       # mn44: two-line stacked row with a bracketed second label line
_MN43_PERSHARE_TWIN = True            # mn43: a DB cell equal to an amount the source side skipped as per-share is not extra
_MN54_BANNER_ROWS = True
_MN56_SHARE_COUNT_LABEL = True
_SHARE_COUNT_TAIL = re.compile(r"주식수(?:\s*[(（]\s*주\s*\d+\s*[)）])?\s*$")   # mn63: a footnote tail '(주1)' may follow the share-count word
_MN66_SHARE_COUNT_ANY_TAIL = True   # mn66: a share-count label may end in any bracketed remark ('(*1)', '(B)', '[F=D+E]', '(주)') and may print spaces ('주식 수')
_SHARE_COUNT_ANY_TAIL = re.compile(r"주식수(?:[(（\[][^()（）\[\]]*[)）\]])*$")


def _is_share_count_label(label: str) -> bool:
    """True for a SHARE COUNT row label ('...가중평균유통보통주식수', with or without a bracketed remark after it)."""
    if _MN66_SHARE_COUNT_ANY_TAIL:
        return bool(_SHARE_COUNT_ANY_TAIL.search(re.sub(r"\s+", "", label or "")))
    return bool(_SHARE_COUNT_TAIL.search(label or ""))


_MN60_SOURCE_SHARE_COUNT_ROW = True   # mn60: the source side keeps '...가중평균유통보통주식수' rows too, like the DB side (mn56)


def _per_share_label_skipped(label: str) -> bool:
    """A per-share row ('주당') is counted, not compared - except a SHARE COUNT row whose label only contains '주당'
    ('보통주 희석주당이익 계산에 사용된 가중평균유통보통주식수'): the DB side compares it (mn56), so the source side must too (mn60)."""
    if not _PER_SHARE.search(label or ""):
        return False
    return not (_MN60_SOURCE_SHARE_COUNT_ROW and _is_share_count_label(label))
_MN55_BRACKETED_MARKER = True
from fin2.extract.note_scope import body_period_banner as _body_period_banner
from fin2.extract.note_scope import period_cell_prior_rows as _period_cell_prior_rows
from fin2.extract.note_scope import blank_prior_pair_rows as _blank_prior_pair_rows
from fin2.extract.note_scope import period_pair_prior_rows as _period_pair_prior_rows
from fin2.extract.note_scope import period_total_prior_rows as _period_total_prior_rows
_MN61_PAREN_MARKER = True              # mn61: a block marker may be printed in round brackets ('(당기)', '(전기)')
_MN62_BANNER_WORD = re.compile(r"^[전당]\d?(?:분기|반기|기)(?:초말|말|초)?[>〉]?$")   # mn62: the whole lead is one period word ('전1분기>'), not '전기손익인식금융자산'
_MN62_ANY_BANNER_ROW = True            # mn62: any short amount-free row that the loader reads as a period banner ('전 1분기>') opens a block
_MN63_PERIOD_END_BANNER = True         # mn63 (b): the loader (R417) reads '전기말 매출채권' alone in a row as a prior banner
_MN63_END_WORD_BANNER = re.compile(r"^(?:전|당)(?:기|분기|반기)말(?!잔[액고]|금액).+$")   # balance words stay no marker (mn53 test)
_MN63_BRACKET_LINES_RAW = True
_MN63_STACKED_INPUT_CELL = True        # mn63 (c): see _read_source_cell
_STACKED_INPUT_CELL = re.compile(r"^[\d,]+원\s*(?:&cr;|\n)[^&]*%", re.S)
_MN63_SPANNED_BANNER_IS_HEADER = True  # mn63: a colspan-copied period banner ('당기말 | 당기말 | ... | 전기말') stays a header row
_MN64_REPEATED_HEADER_IS_MARKER = True   # mn64: a period-word header row BELOW amount rows ("전분기 | 기초잔액 | 증가액 ...") repeats the header of the prior block and stays a marker
_MN65_BANNER_WORD = re.compile(r"^(?:전년동(?:분기|반기|기)|(?:전|당)(?:분기|반기)(?:\d개월|누적))[>〉]?$")   # mn65: exactly the period-only words seen in the data (not text labels like '전기손익인식금융자산')
_MN65_LOADER_BANNER_ROW = True   # mn65: a row that prints only a period word the loader (R417 body_period_banner) reads as a banner opens/closes a block
_MN107_PERIOD_CELL_ROWS = True
_MN109_BLANK_LABEL_REPEAT = True
# mn116 (2026-12-31, note missing_row, S-Oil 20150331002919 separate table 110): an amount wrapped inside its bracket
# ('(&cr;17,463)') is read by _read_source_cell but not by parse_amount, so it was taken for the last text cell of the row.
# The per-share test then judged the amount instead of the label: the source side kept a '주당' row the DB side skips, and
# one amount of the twin row ('2. 중간배당액') was reported as a missing cell.
_MN116_WRAPPED_AMOUNT_IS_NO_LABEL = True
# mn118 (2027-01-01, note missing_row, 대신증권 20220516001852 separate table 106): the label '2<newline>우선주희석주당순이익
# (단위:원)' was read as the amount 2 (first amount in front), so the row had no label and escaped the per-share test.
_MN118_WRAPPED_ORDINAL_LABEL = True
_WRAPPED_ORDINAL_LABEL = re.compile(r"\d\s*(?:\n|&cr;)\s*우선주")
# mn119 (2027-01-01, note missing_row, 세진티에스 20170512002784 separate table 4): a level table nests the period under a
# rowspan category ('매도가능금융자산' | '제 22(당)기' | '유동', then '' | '제 21(전)기' | '유동' with no amount). The loader
# drops the prior term block (R411); here the term was not the leading word of an exact marker, so its amounts stayed
# current and were reported missing. See _nested_term_prior_spans.
_MN119_NESTED_TERM_PRIOR = True
TOOL_VERSION = "mn124"   # mn124 (R521): a bare '주석' tag inside a sentence does not close the note zone, by the loader's own function (모아텍 20141128001632); mn123 (R517): the '전기말 X' rows of a table made of '당기말 X' / '전기말 X' rows only are prior, by the loader's own function (서연이화 20190401004335 table 65); mn122 (R516): see _MN122_REFERENCE_OPENS_NOTHING; mn121 (R471-e): the shared term test also marks a (전) term block below a (당) one with no shared item label (에스엠국일 20240516000579 table 68);mn120 (R504): the shared implicit zones open at '1. 당사의 개요' behind the accounting-information block (오리엔트정공 20140515001594 table 9); mn119: a prior fiscal term printed beside a rowspan category opens a prior block over the term cell's own rows (세진티에스 20170512002784 table 4); mn118: a label wrapped after its ordinal ('2' / '우선주...') is a label (대신증권 20220516001852 table 106); mn117 (R471-d): the shared term test (`note_scope.bare_term_no`) reads more spellings ('제42기당분기', '제14기(2013년)', '제8(당)기말'), so the older blocks below are prior on the source side too; mn116: a wrapped bracketed amount is no label cell (S-Oil 20150331002919 table 110);mn114: a stored total in a row whose label is a sentence naming a price per share clears its missing cell (SK 20260318001157 table 1126);mn113:a balance row may repeat its balance word in the next cell or print a remark in the '비고' column (휴럼 20211115002419 table 70);mn111: a total printed beside a stacked cell is no missing cell when the DB holds it (_undisplace_stack_totals); mn110 (R501): the value-less '전기말' row of a '당기말' / '전기말' pair under one name is no repeated header, it opens no prior block (에코프로 20170330001241 table 200); mn109 (R476): a repeated period header with a BLANK label cell ('' | 전기말 | 전기) opens the prior block too (mn89 read the labelled form only; 17 reloaded filings gave 197 false missing cells); mn108:a source table already stored in full by another DB table yields no missing cell; mn107 (R495): rows whose period cell beside the name says 전기 are prior rows
# mn108 (2026-12-30, note missing_row, 서울반도체 20230515002933 consolidated table 33 / 아이씨디 20240516002212 table 72):
# a DB table with no exact counterpart (its source side lost a row or reads label amounts) was paired with a source table
# that another DB table already holds value for value, and every amount of that table it lacks was reported as missing.
# The cells are stored, so no missing_cell is taken from such a pairing. See _fully_stored_sources. Short sources
# (fewer than _MN108_MIN_AMOUNTS) are left alone: an equal one-amount table elsewhere can be a coincidence.
_MN108_SOURCE_STORED_ELSEWHERE = True
_MN108_MIN_AMOUNTS = 3
# mn111 (2026-12-31, note missing_row, 동방아그로 20220516000956 separate table 60): a total row prints a stacked cell
# ('748,421 / 24,422,400 / 30,480', one line per currency) and a single total beside it ('1,189,821'). The DB keeps the
# stacked cell as printed (only its first amount is aligned, the rest are left-out amounts), while the source side lists
# the single total in front of the stack lines. The order differs, so the stored total was reported as missing.
# See _undisplace_stack_totals.
_MN111_STACK_TOTAL_ORDER = True
# mn106 (2026-12-30, note extra_table, 네패스 20200330004599 consolidated table 36): a valuation-input table stacks unlike inputs in
# one cell ('21,514원&cr;56.12%&cr;…&cr;19,166원'), named line by line by the cell on its left. mn63 reads no amount from such a
# cell while the loader stores the price lines, so 4 of 9 stored amounts had no source and the table paired at 0.45 < MATCH_MIN.
# Here an unpaired table is accepted when every amount is either a source amount or is printed on a line with the same name.
_MN106_LINE_PAIR_TABLE = True
# mn105 (2026-12-30, note extra_row, 서연이화 20190401004335 / 20190401004854 table 65): mn92 (d) took a row whose first line is
# '전기말' for a stacked prior block even when the line break only wraps the label and every value cell prints one line. The
# loader splits a row only when its value cells are stacked; this one it keeps under the label '전기말확정급여채무', which is no
# exact row marker (R411-c), so the 10 stored cells were reported as extra_cell.
_MN105_STACKED_END_NEEDS_STACKED_VALUES = True
# mn104 (2026-12-30, note extra_row, 바이오톡스텍 20161111000298 table 51 / 피제이전자 20151113000292 table 12 / 한창제지
# 20171114000009 table 17): one source row stacks currency or account names in one cell and their amounts line by line in
# another, while other cells of the row have a different line count (the prior column, a collateral column). The stacked
# readings (mn12 / mn86) need one common line count, so the source side read the first line only and the other stored lines
# were reported as extra_cell. See _stacked_line_pairs: the name AND the signed amount must sit on the same line.
_MN104_STACKED_LINE_TWIN = True
# mn102 (2026-12-30, note extra_table, 쏘카 20230322000801 consolidated table 102): a stock-option table prints three
# prices one under the other in most cells ('373,226 409,961 448,673'). The source side reads no amount from such a cell
# while the DB side reads the stored print by its first amount (mn42), so the table shared too little with its source and
# was reported as extra_table. mn77 only clears single cells of a PAIRED table; see _all_amounts_printed.
_MN102_MULTI_PRINT_TABLE = True
# mn101 (2026-12-30, note missing_row, CG인바이츠 20160330003468 table 143 / 두산밥캣 20181114002523 table 86): a stored
# value_raw that is one grouped amount split by line breaks inside its brackets was read as nothing (or as its first
# piece), so the printed cell the DB holds was reported as a missing cell. `_read_db_raw` now reads it like the source
# when the amount is below _MN68_LONE_AMOUNT (a small amount under a '합계' label cannot be identified as a skipped cell).
_MN101_DB_SPLIT_GROUPED = True
# mn100 (2026-12-30, R488): a '당기말 | 전기말' pair under a header that is itself a current word ('당기말>채권>전기말') is read with the
# loader's table-level test, so the prior column is prior on the source side as well.
# mn99 (2026-12-29, note extra_table, 금강철강 20220812000643 table 143): mn24 left EVERY blank-first-cell row out of the
# superset reading, also the rows the loader does load (R295 text in the label area, R295-b '합 계' in a value cell). The
# totals of a share-count table were then missing from the source side, the table shared too little with the stored one
# and was reported as extra_table. The superset reading now drops only the rows `_blank_label_flags` says the loader drops.
_MN99_LOADED_BLANK_FIRST_ROW = True
# mn98 (2026-12-29, note extra_row, 네패스 20210322001190 separate/consolidated): the loader stores the first line of a stacked
# valuation-input cell ('50,800원&cr;65.66%&cr;...', R427-b) while mn63 (c) reads the source cell as no amount, so the stored
# amount was an extra cell. The first line only clears an equal extra DB cell of the paired table, so the rule adds no finding.
_MN98_STACKED_INPUT_TWIN = True
# mn97 (2026-12-29, R471-c): '제44(분)기' is a bare fiscal term too (shared `note_scope._BARE_TERM_HEAD`), so the blocks of
# the older terms below it are prior on the source side as well.
# mn96 (2026-12-29, note missing_row, DL 20230317000003 separate table 98): a disposition statement prints the whole
# appropriation stack in one label cell ('... 배당금 현금배당 주당배당금(률) : ...'). The DB side read the whole label as a
# per-share row and skipped the stored dividend TOTAL, while the source side reads it line by line, so a stored amount
# was reported as a missing cell. A dividend named BEFORE the first '주당' plus a value of 1억원 or more is a total: no
# dividend per share is that large. The row stays skipped; its printed number (sign kept) only clears a missing cell of
# the same amount, so the rule cannot add a finding.
_MN96_DIVIDEND_TOTAL_UNDER_STACKED_LABEL = True
_MN96_DIVIDEND_BEFORE_PER_SHARE = re.compile(r"^(?:(?!주당).)*배당.*주당배당", re.S)
_MN96_MIN_TOTAL_WON = 100_000_000


def _is_dividend_total_row(label: str, value_won) -> bool:
    """mn96 - a stored dividend total whose stacked label also names the dividend per share."""
    return bool(_MN96_DIVIDEND_TOTAL_UNDER_STACKED_LABEL and value_won is not None
                and abs(value_won) >= _MN96_MIN_TOTAL_WON
                and _MN96_DIVIDEND_BEFORE_PER_SHARE.search(re.sub(r"\s+", "", label or "")))


# mn114 (2026-12-31, note missing_row, SK 20260318001157 table 1126 / 20260515001990 table 665): a commitment table carries the
# description SENTENCE in the row label ('... 지분을 주당 5천원에 매도할 수 있는 권리 ... 3,150백만원의 금융부채를 인식하고 있습니다.').
# The DB side read the '주당' inside the sentence and skipped the whole row, while the source side reads the counterparty cell
# as the row name, so the stored 3,150 million was reported as a missing cell. The row stays skipped; as in mn96 a total of
# 1억원 or more outside a per-share column only clears a missing cell of the same amount, so the rule cannot add a finding.
_MN114_NARRATIVE_ROW_TOTAL = True
_MN114_SENTENCE_END = re.compile(r"다[.]$")


def _is_narrative_row_total(label: str, col_label: str, value_won) -> bool:
    """mn114 - a stored total of a row whose label is a sentence that mentions a price per share."""
    return bool(_MN114_NARRATIVE_ROW_TOTAL and value_won is not None and abs(value_won) >= _MN96_MIN_TOTAL_WON
                and not _PER_SHARE.search(col_label or "")
                and _MN114_SENTENCE_END.search((label or "").strip()))


# mn95 (2026-12-29, note extra_table, 삼성제약 20140515000282 tables 5-16): see _legacy_zone_tables
_MN95_SENTENCE_IS_NO_MARKER = True
# mn122 (2027-01-01, R516): a document whose only marker phrases are sentences sending the reader to an attached report
# (세원정공 20140303000364) prints no notes; the bad debt / inventory tables behind such a sentence are no note tables.
_MN122_REFERENCE_OPENS_NOTHING = True
# mn125 (2027-01-01, R523): a line that only sends the reader to the attached report ('별첨 연결재무제표에 대한 주석 참조', 아시아종묘
# 20141229000301) closes a zone instead of opening one, and the report form's debt securities tables are no note tables - the
# loader's own tests (`legacy_notes.reference_marks`, `is_debt_form_table`). Otherwise every table the loader now leaves out
# would be reported missing.
_MN125_REFERENCE_CLOSES_ZONE = True
# mn126 (2027-01-01, R529): the shared zone test reads '주석1) 재무제표 작성기준' (일신석재 20141113000370) as a note opening.
TOOL_VERSION = "mn126"   # supersedes the value above (R529)
# mn127 (2027-01-01, R530): the prior total row ('전기 합계') below '당기 합계' and the rows between them are prior, as in the loader.
TOOL_VERSION = "mn127"   # supersedes the value above (R530)
# mn128 (2027-01-02, R532): one amount split over SPANs at a thousands comma ('36,400' / ',000', 20160330004049) is read as one
# amount, with the loader's own function. The machine took the front piece and reported the correctly stored value as wrong.
_MN128_SPAN_SPLIT_AMOUNT = True
TOOL_VERSION = "mn128"   # supersedes the value above (R532)
# mn129 (2027-01-02, R471-f): the shared term test reads the printed 당/전 word when the term numbers are misprinted
# ('제 60(당) 기' below '제 61(당) 기', 20190329003396 table 3), so those prior rows are prior on the source side too.
TOOL_VERSION = "mn129"   # supersedes the value above (R471-f)
# mn130 (2027-01-02, R535): the shared period-cell test reads '제 21(전)기' beside a category, also when its row prints an amount
# (mn119 covers only a term row without amounts).
TOOL_VERSION = "mn130"   # supersedes the value above (R535)
# mn94 (2026-12-29, note extra_table, KB금융 20180515001957 table 277): the qualifier strip of mn53 read the zero balance row
# '전기말(기업회계기준서 제1109호 반영전) | -' as a prior banner and dropped the current adjustment rows below it. A printed dash
# is a value: the loader (body_period_banner) takes no row with any amount text for a banner.
_MN94_DASH_ROW_IS_NO_QUALIFIED_MARKER = True
# mn93 (2026-12-29, note extra_table, 이마트 20190515000734 table 31): see _is_mixed_period_header
_MN93_MIXED_PERIOD_HEADER = True
# mn92 (2026-12-29, note missing_row): four row shapes the loader drops as prior period (R411-c / R417) but the machine kept
# as current, so their amounts were reported missing.
# (a) 링크제니시스 20170330001660 table 47: a balance row with share counts ('2015.01.01(전기초) | 37,689주') was taken for a row
#     with an item label of its own, so no '전기초'/'전기말' balance block was read.
# (b) 셀트리온제약 20160513005093 table 47: full-width banners '전기' ... '당기'; a '당기말' row inside the prior block closed it.
# (c) 셀리드 20230811001735 table 63: a full-width banner '전기초 결손금에 미치는 영향' opens a prior block.
# (d) 삼영이엔씨 20160330001248 table 69: a stacked '전기말&cr;취득' row below the stacked '당기말&cr;취득' row is the prior block.
_MN92_SHARE_COUNT_CELL = True
_MN92_BANNER_SPANS = True
_MN92_PRIOR_OPENING_BANNER = True
_MN92_STACKED_PRIOR_END = True
_SHARE_COUNT_CELL = re.compile(r"\(?-?\d{1,3}(?:,\d{3})*\)?\s*주")
_PRIOR_OPENING_BANNER = re.compile(r"^전(?:기|분기|반기)초.*영향$")   # an effect sub-heading; balance words are none
_CURRENT_LEAD = re.compile(r"^[<\[(（]?당(?:기|[1-4]?분기|반기)")
_FOOTNOTE_MARK = re.compile(r"\(\s*(?:주|\*)\s*\d*(?:\s*,\s*\d+)*\s*\)")
# mn91 (2026-12-29, note missing_row): the header collection of _prior_columns stopped too early, so the 전기 column was read
# as current and reported as missing: (a) a period-word stub copied by rowspan ('당기말 | 당반기말 | 전기말') was taken for a
# body marker row (mn50), (b) a full-width title number on the first line ended the header before it began.
_MN91_PERIOD_HEADER = True
# mn90 (2026-12-29, order 0023, 우진플라임 20140530000185 table 129): the inner stack of mn86 with a year-shaped line ('54,696&cr;2,039&cr;
# 5,187&cr;583&cr;363') was not split, so the rows the loader now stores (R478) were reported as extra. Same line test as mn48.
# A one-line amount beside the stack (20170330000872 table 30) no longer blocks the split either; the loader keeps it on the base row.
# mn89 (2026-12-29, order 0020): mirrors R476 - a header row repeated below amount rows with a header word, a year or the corner text
# as its label and only period words beside it ('구분 | 전기말', '2013년 | 전기 | 전기말') opens / closes the prior block.
_MN89_REPEATED_PERIOD_HEADER = True
# mn88 (2026-12-29, order 0019): current-period cells reported as extra although DB = original. (a) a number followed by a stray
# mark ('86727,', '327,747 .', '(3,976,512)_', '8,695,8 08 &cr;===========') or printed '3700원/주' was read as no amount; the loader
# reads it. (b) 일성건설 20191114001908 table 28: a '전기말' banner copied over every column but the last (blank) one stayed a header
# level, so every column read as prior and the current block had no source cell.
_MN88_STRAY_TAIL = True
_MN88_BANNER_WITH_BLANK_CELLS = True
# a dot counts only behind a grouped number: '99.' stays an item number (mn14)
_STRAY_TAIL = re.compile(r"(?:(?<=[\d)])\s*[,_]|(?<=,\d{3})\s*\.|(?<=[\d)])(?:\s|&cr;)*={3,})\s*$")
_UNGROUPED_WON_PER_SHARE = re.compile(r"(\d{4,})\s*원\s*/\s*주")
# mn87 (2026-12-28): a printed '&cr;' was read as text. (a) HMM 20170331005062 table 131: the unlabeled total row
# '&cr; | (497,803)' counted as labelled, so R375 rows were reported missing. (b) 네패스 20190814001975 table 135: the header
# '&cr;전   기   말' was no prior word, so the prior columns the loader leaves out (R411) were reported missing.
# mn86 (2026-12-28, 태양금속공업 20220630000614 table 71): a guarantee / credit-line table stacks the bank names and amounts
# inside one row while the first text cell (the company) is a single line. The loader splits the row line by line; the
# source side read one amount only and reported the stored table as extra_table. See _inner_stacked_lines.
# mn85(2026-12-28, 스틱인베스트먼트 20190328001967 table 92, 넵튠 20181128000449 table 85): a header block whose two stub cells
# ('당분기 | 회사명') span the header rows is copied down by the filled grid; the lower header row then led with '당분기' and
# was taken for a body marker (mn50), so the header stopped there and the '전기' / '전분기' columns stayed current.
_MN85_COPIED_STUB_HEADER = True
# mn84 (2026-12-28, 아이씨디 20140214000585): an old-layout document with no printed note marker line is read by the loader
# through the implicit zones (R416-c: a numbered note heading right after the statements). The source side only knew the
# printed markers, read no note table at all and reported every stored table as extra_table.
_MN84_IMPLICIT_ZONES = True
# mn82 (2026-12-28, 싸이맥스 20201113000405 table 155): a cell printed in exponent notation ('2.319E+10') is loaded by
# `report_lines.parse_amount` as 23,190,000,000, but the source side read no amount from it, so the stored cell was
# reported as an extra DB cell again after each tool version (closed as mn6, re-registered as mn80).
_MN82_EXPONENT_CELL = True
_EXPONENT_CELL = re.compile(r"\s*(?:\(\s*)?-?\d(?:\.\d+)?E\+\d{1,2}\s*\)?\s*")
# mn81 (2026-12-28, R471-b): the shared term test also reads '제N기분기', '제N(1분)기' and '제N(반)기말' as a term.
# mn80(2026-12-28, R471, 이수앱지스 20140515000758): the loader drops the row blocks of older fiscal terms ('제13기>미수금' under
# '제14기 1분기>미수금'); the same table test (`note_scope.term_block_marks`) opens those blocks here.
# mn79 (2026-12-28, R462, 일양약품 20230316000222): the loader reads '제 51(전) 기' as the prior period. Columns follow through the shared
# `period_rank`; a row that prints only such a term ('제 51(전) 기' ... '제 52(당) 기') opens / closes the prior block here too.


def _term_banner(text: str) -> int | None:
    """mn79 - 1/0 for a row text the loader reads as a prior / current fiscal-term banner, None for any other text."""
    from fin2.extract import note_scope as ns
    if not ns._R462_TERM_PERIOD:
        return None
    text = re.sub(r"&cr;", "", text or "")
    if ns._prior_term_at(ns._segments(text)) is not None:
        return 1 if _body_period_banner(text, ()) == 1 else None
    return 0 if ns.names_current_term(text) and ns.prior_ending_banner(text, ()) else None


# mn77 (2026-12-27, 대주산업 20220516000978, 일양약품 20230316000222): a current-period cell that prints several amounts and that the
# source side reads as no amount ('626,760  500,000') is stored by the loader as that print (value_raw, no value_won). The DB side
# reads its first amount (mn42), so the stored print was reported as an extra DB cell. The finding is dropped only when the SAME
# print is in a current-period cell of the paired source table; prior columns and prior blocks are not remembered.
_MN77_SAME_MULTI_PRINT = True
_MN77_GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+")
# mn76 (2026-12-27, POSCO홀딩스 20150331003151 table 108, S-Oil 20150331002919 table 119, 케이피엠테크 20190814002026 table 19):
# a valueless DB cell keeps the printed text in value_raw, but three prints of it were not read back, so the source side reported
# a missing cell for text the DB holds: digits broken by line breaks inside brackets ('(10,170,07\n4\n)'), dot-grouped thousands
# ('538.897'), and the 2nd+ amount of a multi-amount cell ('281,457\n9,595', read by its first amount only).
_MN76_PRINTED_RAW_CELL = True
_MN76_DOT_THOUSANDS = re.compile(r"\(?-?\d{1,3}(?:\.\d{3})+\)?")
# mn75 (2026-12-27, 라닉스 20210514001527 table 61): a DECIMAL amount printed with its own unit, '6,149.72원/주' (R433/R415) or
# '1,607.56 원', is stored by the loader as the ROUND_HALF_UP integer. The source side read neither form, so the stored amount was
# reported as an extra DB cell (note extra_row). '1,161.20원' without a space stays with mn46.
_MN75_DECIMAL_WON_UNIT = True
_DECIMAL_WON_UNIT_CELL = re.compile(
    r"^(\(\s*-?|-)?\s*(\d{1,3}(?:,\d{3})*\.\d+|\d+\.\d+)\s*\)?(?:\s+원|\s*원\s*/\s*주)\s*\)?$")


def _read_decimal_won_unit(cell: str) -> int | None:
    """mn75 - the signed ROUND_HALF_UP integer of a decimal '원/주' or ' 원' cell, else None."""
    m = _DECIMAL_WON_UNIT_CELL.match((cell or "").strip()) if _MN75_DECIMAL_WON_UNIT else None
    if not m:
        return None
    v = int(Decimal(m.group(2).replace(",", "")).to_integral_value(rounding=ROUND_HALF_UP))
    return -v if m.group(1) else v


# mn74 (2026-12-27, 기업은행 20190401004404 consolidated table 32): a roll-forward table whose first data row is a balance row with a
# colspan label and only a dash ('전기말 | 전기말 | 전기말 | 전기말 | -' in the filled grid) was taken for a spanned period banner (mn63),
# so it joined the column header, every column read as prior and the current rows had no source cell (extra_cell, DB = original).
_MN74_SPANNED_DASH_BALANCE_ROW = True
# mn73 (2026-12-27, 파크시스템스 20220321001339 separate table 48): a row that prints only a round-bracketed period word followed
# by the item name ('(전기말) 매출채권', '(당기말) 매출채권및계약자산') is a block marker. The loader (R417 body_period_banner) reads it so
# and keeps the current block only (R411); the exact-word tests missed it and reported the prior block's amounts as missing.
_MN73_BRACKET_PREFIX_BANNER = True
_BRACKET_PREFIX_BANNER = re.compile(r"^[(（](?:전|당)(?:기|분기|반기)(?:말|초)?[)）](?!잔[액고]|금액).+$")
_MN34_PRIOR_ROW_BLOCKS = True
_MN50_MOVEMENT_TABLE = True
_MN53_QUALIFIED_MARKER = True          # mn53: a marker row may carry a parenthesised qualifier ('전기말(재작성된 금액):') when it prints no amount
_MN52_CR_IN_MARKER = True               # mn52: line breaks inside a marker ('&cr;전기말', '전&cr;기&cr;말') are dropped
_MN51_SEMICOLON_MARKER = True          # mn51: a block marker may end in ';' ('전기말;', '당반기말;')
_MARKER_TAIL = r"[\s:：;；]+$"
_MN34_PAIR_READ = True
_MN38_PRIOR_SIBLING = True
_MN34_LABEL_LIKE_ELSEWHERE = True
_PRIOR_MARKS = frozenset({"전기말", "전분기말", "전반기말", "전기", "전분기", "전반기", "직전기말"})
_CURRENT_MARKS = frozenset({"당기말", "당분기말", "당반기말", "당기", "당분기", "당반기"})
_PAIR_READ = re.compile(r"^\s*([\d,]+)\s*\+?\s*(?:&cr;|\n)?\s*\(\s*-?[\d,]+\s*\)\s*$")
_MN32_DROP_PRIOR_COLUMNS = True
# mn40 (2026-12-12, 대창솔루션 20250321001102 표 81): the leading cell of a row is the row label even when it is a bare
# digit string with no thousands separator ('24010700' = a project code, next cell '2024-01-24'). The machine read it as the
# amount 24,010,700 and took the date as the label, so the loader's (correct) row looked like a missing amount.
_MN40_STUB_CODE_LABEL = True
_MN41_THIRD_CELL_MARKER = True      # mn41, see _prior_block_rows
# mn42: a cell that prints several amounts one under the other ('2,500,000,000 &cr;2,400,000,000': one amount per bank in a
# collateral table) is stored by the loader as the printed text in value_raw with the line breaks folded to spaces and no
# value_won. The source side reads such a cell by its first line; the DB side read nothing, so the stored cell looked missing.
_MN42_MULTI_AMOUNT_RAW = True
_MULTI_AMOUNT_RAW = re.compile(r"\(?-?\d{1,3}(?:,\d{3})+\)?(?:\s+\(?-?\d{1,3}(?:,\d{3})+\)?)+")
_STUB_CODE = re.compile(r"^\d{5,}$")
_BARE_YEAR = re.compile(r"^(19|20)\d\d$")

MIN_AMOUNT = 1000                 # |printed| below this is not compared (see mn2)
_PER_SHARE = re.compile(r"주당")
_WON_PER_SHARE_CELL = re.compile(r"\d\)?\s*원\s*/\s*주\)?\s*$")   # mn57 (R433): a cell printing its own unit as 원/주
# mn60 (2026-12-20, R439, 20150515002556 / 20181016000234): a negative printed in brackets before the unit '(1,797)원/주' is the same
# kind of cell (the \)? after the digit); before, it became the row label, the 주당 skip failed and the EPS cell was paired with the
# share-count row of the same table (issues 1349466, 1353709).
# mn58 (R436 audit, HMM 20240320001402 table 872): a note-reference cell ('39번', '19번,34번') between the row label and the
# amounts is no label. The source side read it as the innermost text cell, so the 주당 test saw '39번' instead of '기본주당손익',
# the EPS row was not skipped like the DB side skips it, and its amounts were reported as missing cells.
_MN58_NOTE_REF_CELL = True
# mn67 (2026-12-26, R411-l, 20200330002767 table 57): a block marker in angle brackets followed by the item name
# ('<전기말> 확정급여 지급액'). The loader reads the bracketed word as the row mark; the exact-word test saw the whole
# label and reported the prior row's amounts as missing cells.
_MN67_ANGLE_PREFIX_MARKER = True
_ANGLE_PREFIX_MARKER = re.compile(r"<([^<>]+)>")
# mn68 (2026-12-26): a DB cell the machine leaves out of the comparison (a value_raw bundle or tail it cannot read as one amount:
# '48,810,934주', '3,100,000 (제1공장)', '185,962,739 24,000,000 -'; a 주당 row) was reported as a missing cell when the source side
# did read it, and recheck reopened issues that a reload had fixed (220 of 251). Such a cell now answers a missing amount it prints.
_MN68_SKIPPED_CELL_PRINTS_IT = True
_MN68_LONE_AMOUNT = 100_000             # from this size the amount alone identifies the cell; below it the row label must agree too
_RAW_AMOUNT = re.compile(r"(?<![\d,.])\d{1,3}(?:,\d{3})+(?![\d,])|(?<![\d,.])\d{4,}(?![\d,])")
# mn69 (2026-12-26, R449 rows): (a) an amount printed with a space before its comma ('160 ,130 (EUR 122,800)') counts as printed in a
# left-out cell; (b) a small amount whose row label differs is accepted when exactly one left-out cell of the table STARTS with it and
# goes on with other text ('1,093원(USD당 누적이익100원 도달시 해지)').
_MN69_LEADING_AMOUNT = True
_SPACED_COMMA = re.compile(r"(?<=\d)\s+(?=,\d{3}(?!\d))")
_MN59_HEADER_ROW_NOT_MARKER = True   # mn59: a row led by a period word whose other cells are header words is no block marker
_NOTE_REF_CELL = re.compile(r"(?:주석\s*)?\d{1,3}\s*번?(?:\s*,\s*\d{1,3}\s*번?)*")

MATCH_MIN = 0.5
MAX_FINDINGS = 400
_WS = re.compile(r"\s+")


@dataclass
class SrcTable:
    idx: int
    basis: str                       # consolidated / separate
    amounts: list = field(default_factory=list)    # [(printed_int, row_label, col)]
    n_skipped: int = 0               # zero / decimal / unreadable numeric-looking cells
    values: tuple = ()
    valueset: Counter = field(default_factory=Counter)
    alt_amounts: list = field(default_factory=list)     # merged cells repeated in every covered cell
    alt_values: tuple = ()
    labels: frozenset = frozenset()
    prior_valueset: Counter = field(default_factory=Counter)   # mn38: amounts of the cells dropped as prior period
    prior_only: bool = False                                    # mn38: every cell was dropped as prior period
    pershare_valueset: Counter = field(default_factory=Counter)  # mn43: amounts skipped on the source side as per-share cells
    multi_prints: set = field(default_factory=set)              # mn77: current-period multi-amount prints read as no amount
    line_pairs: Counter = field(default_factory=Counter)        # mn104: (amount, line name) printed on one line of a row


@dataclass
class Result:
    verdict: str = "clean"
    findings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def _clean(s: str) -> str:
    return (s or "").strip()


def _read_amount(cell: str):
    """Printed integer of a cell, None when it is not a non-zero integer amount."""
    v = mc.parse_amount(cell)
    if not isinstance(v, float) or v == 0 or v != int(v):
        return None
    if _is_year(int(v)):
        return None
    return int(v)


_CR = "&cr;"


def _read_pair(cell: str):
    """mn34 (d) - the first amount of a cell that prints two amounts, the second in brackets ('2,000,000,000 (2,000,000,000)',
    '1,005,420,627 &cr;(565,351,225)', '45,621,912 +\\n(45,621,912)'). Read the same on both sides; None otherwise."""
    if not _MN34_PAIR_READ or not cell:
        return None
    m = _PAIR_READ.match(cell)
    if not m:
        return None
    return _read_amount(m.group(1))


_MN72_BREAK_ONLY_CELL_IS_BLANK = True


def _blank_break_only_cells(grid) -> list:
    """mn72 (b, 20170515004025 consolidated table 145) - a cell that holds only '&cr;' prints nothing. The loader reads it as blank; here it
    counted as text beside '<전기>', so that row was taken for a header row and the prior block for current rows."""
    if not _MN72_BREAK_ONLY_CELL_IS_BLANK:
        return grid
    return [["" if c and not c.replace("&cr;", "").strip() else c for c in row] for row in grid]


def _term_row_marks(grid) -> dict:
    """mn80 (R471) - {row index: 1 prior / 0 current} of bare fiscal-term rows, by the loader's own table test."""
    from fin2.extract import note_scope as ns
    seq = []
    for i, row in enumerate(grid):
        cells = [c for c in row if c and c.strip()]
        if not cells:
            continue
        sub = next((c for c in cells[1:] if c != cells[0]), "")
        seq.append((i, cells[0], "" if _read_source_cell(sub) is not None else sub))
    return ns.term_block_marks(seq)


def _repeated_header_banner(grid, i: int) -> int | None:
    """mn89 (R476) - 1 / 0 when row `i`, below an amount row, repeats the header with period words only; None otherwise."""
    from fin2.extract import note_scope as ns
    row = grid[i]
    if len(row) < 2 or not (_MN109_BLANK_LABEL_REPEAT or (row[0] or "").strip()):
        return None
    above = [any(_read_source_cell(c) is not None for c in r[1:]) for r in grid[:i]]
    if not any(above):
        return None
    corner = [r[0].replace("&cr;", "") for r in grid[:above.index(True)] if r and r[0]]
    mark = ns.repeated_period_header((row[0] or "").replace("&cr;", ""), [c.replace("&cr;", "") for c in row[1:] if c and c != row[0]], corner)
    return None if mark is None else int(mark == 1)


def _is_mixed_period_header(grid, i: int) -> bool:
    """mn93 (이마트 20190515000734 consolidated table 31) - the second header row of a two-level header, printed under company
    names ('' | 전기말 | 당분기말 | 전기말 | ...): the own grid leaves the rowspan-covered label cell blank, so the row led with a
    prior word and every data row below became a prior block. A row above every amount whose printed cells are all period
    words, naming BOTH the current and the prior period, names the columns."""
    words = [re.sub(r"[\s:：]+", "", c.replace("&cr;", "")) for c in grid[i] if c and c.strip()]
    if len(words) < 2 or any(w not in _PRIOR_MARKS and w not in _CURRENT_MARKS for w in words):
        return False
    if not (any(w in _PRIOR_MARKS for w in words) and any(w in _CURRENT_MARKS for w in words)):
        return False
    return not any(_read_source_cell(c) is not None for r in grid[:i] for c in r[1:])


def _prior_block_rows(grid) -> set:
    """mn34 (a) - indices of the rows that belong to a prior-period row block: from a row whose leading cell is a
    prior-period marker (exact word, so '전기말 잔액' is no marker) until the next current-period marker. The
    marker row itself counts. Header rows (leading cell '구분' etc.) do not start a block."""
    if not _MN34_PRIOR_ROW_BLOCKS or not grid:
        return set()
    grid = _blank_break_only_cells(grid)
    out = set()
    state = False
    marks = []                                                  # (row index, 1 prior / 0 current) of every marker row
    terms = _term_row_marks(grid)                               # mn80
    for i, row in enumerate(grid):
        # mn37: the loader reads the block markers with a colon too ("전기 :", "당분기 :" as in the DB column labels)
        # mn41: a marker can sit in the THIRD cell when two label cells above it are rowspan-covered
        # ('관계기업' | 'Celloram,Inc.' | '당반기말' / '' | '' | '전 기 말'); only the exact marker words count, so a wider look is safe
        lead = next((re.sub(_MARKER_TAIL if _MN51_SEMICOLON_MARKER else r"[\s:：]+$", "", re.sub(r"\s+", "", c.replace("&cr;", "") if _MN52_CR_IN_MARKER else c)) for c in row[:(3 if _MN41_THIRD_CELL_MARKER else 2)] if c and c.strip()), "")
        # mn55 (2026-12-18, 크레버스 20240809000344 table 36): a block marker row can be printed in angle / square brackets
        # ('<당반기말>', '<전기말>', '[전기말]'); the loader reads the bracketed word as the period banner, the exact-word test
        # saw '<전기말>' and reported the prior block's amounts as missing cells (크레버스 374 issues of one company)
        if _MN55_BRACKETED_MARKER:
            b = re.fullmatch(r"[<〈\[]([^<>〈〉\[\]]+)[>〉\]]", lead)
            if b:
                lead = b.group(1)
            elif _MN61_PAREN_MARKER:
                # mn61 (2026-12-23, 금강철강 20160330003018 table 149): the same marker printed in round brackets
                # ('(당기)', '(전기)'); the prior block was read as current rows and its totals paired with the stored row
                p = re.fullmatch(r"[(（]([^()（）]+)[)）]", lead)
                if p:
                    lead = p.group(1)
        if _MN67_ANGLE_PREFIX_MARKER:
            a = _ANGLE_PREFIX_MARKER.match(lead)
            if a and (a.group(1) in _PRIOR_MARKS or a.group(1) in _CURRENT_MARKS):
                lead = a.group(1)
        # mn53 (20200330004464 table 18): the loader reads a short amount-free row as a period banner, so '전기말(재작성된 금액):'
        # opens the prior block there too; the exact-word test missed it and the block's amounts were reported as missing cells
        if (_MN53_QUALIFIED_MARKER and lead not in _PRIOR_MARKS and lead not in _CURRENT_MARKS
                and not any(_read_source_cell(c) is not None for c in row[1:])
                and not (_MN94_DASH_ROW_IS_NO_QUALIFIED_MARKER         # mn94: '-' beside the label is a printed value
                         and any(c != row[0] and _DASH_CELL.match(re.sub(r"\s+", "", c or "")) for c in row[1:]))):
            q = re.sub(r"\([^()]*\)$", "", lead)
            if q != lead and q:
                lead = q
        # mn54 (2026-12-18, 메드팩토 20211115001162 table 43): the loader (R417) reads a short amount-free row that is only a
        # period word plus a header word ('전기 변동액', '당분기 신규계상액') as a period banner; the exact-word test missed
        # it, so the prior block's amounts were reported as missing cells (737 issues of one company)
        banner = None
        if (_MN54_BANNER_ROWS and lead not in _PRIOR_MARKS and lead not in _CURRENT_MARKS
                and not any(_read_source_cell(c) is not None for c in row[1:])):
            # mn62 (2026-12-23, 에이스침대 20220513000722 table 28): the loader (R417) reads EVERY short amount-free row that is
            # a period word as a banner ('전 1분기>', '전 3분기 >'), not only the '...변동액' / '...신규계상액' forms; the machine
            # kept the prior block as current rows and reported its amounts as missing cells (695 issues of one company)
            # only a row whose lead is its ONLY non-blank cell: '전기초 | 자본금 | ...' is a header row and '당기손익 | 12' a data row
            banner = (_body_period_banner(lead, ()) if (re.search(r"(?:변동액|신규계상액)$", lead)
                                                         or (_MN62_ANY_BANNER_ROW and _MN62_BANNER_WORD.match(lead)
                                                             and sum(1 for c in row if c and c.strip()) == 1)
                                                         # mn63: a period-END word followed by the item name ('전기말 매출채권') printed alone in its row
                                                         or (_MN63_PERIOD_END_BANNER and _MN63_END_WORD_BANNER.match(lead)
                                                             and sum(1 for c in row if c and c.strip()) == 1)
                                                         # mn65: a single-cell row that is only a prior/current-year-same-period word the loader reads as a banner
                                                         # ('<전년동기>', '<전반기3개월>', '<전반기누적>', '(전분기누적)', '<당반기누적>')
                                                         or (_MN65_LOADER_BANNER_ROW and _MN65_BANNER_WORD.match(lead)
                                                             and sum(1 for c in row if c and c.strip()) == 1)) else None)
        if banner is None and lead not in _PRIOR_MARKS and lead not in _CURRENT_MARKS:
            banner = _bracket_prefix_banner(row)                # mn73
            if banner is None and len({c for c in row if c and c.strip()}) == 1:
                banner = _term_banner(lead)                     # mn79
            if banner is None:
                banner = terms.get(i)                           # mn80
            if banner is None and _MN89_REPEATED_PERIOD_HEADER:
                banner = _repeated_header_banner(grid, i)       # mn89
        # mn59 (2026-12-20, 노랑풍선 20250319000908 table 16): a header row whose label cell is rowspan-covered starts with
        # the period word ('전기 | 당기 | 해외사업환산차익 | 누 적'). Its other cells are header words, not amounts and not
        # blank, so it is no block marker; read as one it made every data row below a prior row and the table vanished
        # (prior_only), so the machine paired the DB table with another table of the same company row label.
        if _MN59_HEADER_ROW_NOT_MARKER and (lead in _PRIOR_MARKS or lead in _CURRENT_MARKS or banner is not None):
            # header words only: a cell that repeats the marker ('당분기 :'), a dash ('-') or an amount keeps the row a marker
            rest = [re.sub(r"[\s:：]+$", "", re.sub(r"\s+", "", c)) for c in row[1:] if c and c.strip()]
            words = [c for c in rest if c not in _PRIOR_MARKS and c not in _CURRENT_MARKS and c != lead]
            marks_skip = bool(words) and all(_read_source_cell(c) is None and re.search(r"[가-힣A-Za-z]", c) for c in rest)
            # mn64 (2026-12-23, 동국S&C 20151111000144 table 11, 361 issues): the header row of the first block sits above every
            # amount row (mn59 case); a row of the same shape BELOW amount rows is the repeated header of the prior block and
            # opens it (the loader stores the current block only)
            if (_MN64_REPEATED_HEADER_IS_MARKER and marks_skip
                    and any(_read_source_cell(c) is not None for r in grid[:i] for c in r[1:])):
                marks_skip = False
        else:
            marks_skip = False
        if not marks_skip and _MN93_MIXED_PERIOD_HEADER and _is_mixed_period_header(grid, i):
            marks_skip = True
        if marks_skip:
            pass
        elif lead in _PRIOR_MARKS or banner == 1:
            state = True
            marks.append((i, 1))
        elif lead in _CURRENT_MARKS or banner == 0:
            state = False
            marks.append((i, 0))
        if state:
            out.add(i)
    # mn50 (mirrors R421): a table whose first row is the prior marker and whose LAST row is the current marker is a
    # movement table of the current period - only the marker row itself is prior
    # (header rows without any amount may sit above the first marker row, like the loader's "first row with a line")
    if (_MN50_MOVEMENT_TABLE and len(marks) == 2 and marks[0][1] == 1 and marks[1] == (len(grid) - 1, 0)
            and marks[1][0] - marks[0][0] > 1
            and not any(_read_source_cell(c) is not None for row in grid[:marks[0][0]] for c in row[1:])):
        return {marks[0][0]}
    if _MN70_BALANCE_ROWS:
        out = _apply_balance_rows(grid, marks, out)
    return (out | _bracketed_prior_spans(grid) | _banner_prior_spans(grid) | _stacked_prior_end_rows(grid)
            | _nested_term_prior_spans(grid))


def _nested_term_prior_spans(grid) -> set:
    """mn119 - rows covered by a prior fiscal-term cell ('제 21(전)기') that sits beside a rowspan category. `grid` is the
    own grid (a covered cell is blank). All of these must hold: the category cells left of the term are blank, the term's
    row prints no amount and no second period, and the same column holds a current term above. The block ends at the
    first row that prints something in the term column or left of it."""
    out: set = set()
    if not _MN119_NESTED_TERM_PRIOR:
        return out

    def blank(cell) -> bool:
        return not (cell or "").replace("&cr;", "").strip()

    for i, row in enumerate(grid):
        k = next((j for j, c in enumerate(row) if not blank(c)), 0)
        if k not in (1, 2) or _term_banner(row[k]) != 1:
            continue
        if any(_read_source_cell(c) not in (None, mc._EMPTY) or _term_banner(c) is not None for c in row[k + 1:] if c):
            continue
        if not any(len(r) > k and r[k] and _term_banner(r[k]) == 0 for r in grid[:i]):
            continue
        end = i + 1
        while end < len(grid) and len(grid[end]) > k and all(blank(c) for c in grid[end][:k + 1]):
            end += 1
        out.update(range(i, end))
    return out


def _lone_word(row) -> str | None:
    """mn92 - the text (spaces and trailing colon removed) of a row that prints its first cell only, else None."""
    if not row or not (row[0] or "").strip() or any(c and c.strip() and c != row[0] for c in row[1:]):
        return None
    return re.sub(_MARKER_TAIL, "", re.sub(r"\s+|&cr;", "", row[0]))


def _banner_prior_spans(grid) -> set:
    """mn92 (b) - rows from a lone prior banner ('전기', '전기초 결손금에 미치는 영향') to the next lone current banner ('당기').
    A '당기말' row WITH amounts inside the span is the prior block's end balance. An exact-word span needs its closing
    banner; the '전기초 …' sub-heading runs to the closing banner or to the end of the table."""
    out: set = set()
    start, open_ended = None, False
    for i, row in enumerate(grid):
        word = _lone_word(row)
        if word is None:
            continue
        opening = bool(_MN92_PRIOR_OPENING_BANNER and _PRIOR_OPENING_BANNER.match(word)
                       and _body_period_banner(word, ()) == 1)
        if start is None and (opening or (_MN92_BANNER_SPANS and word in _PRIOR_MARKS)):
            start, open_ended = i, opening
        elif start is not None and _CURRENT_LEAD.match(word):   # '당기', '당기초', '당기 변동액' all end the block
            out.update(range(start, i))
            start, open_ended = None, False
    if start is not None and open_ended:
        out.update(range(start, len(grid)))
    return out


def _stacked_prior_end_rows(grid) -> set:
    """mn92 (d) - a stacked row whose first line is a prior END word ('전기말&cr;취득&cr;기타증감') below a stacked row whose
    first line is a current END word: the loader splits it and drops every line as the prior block."""
    out: set = set()
    if not _MN92_STACKED_PRIOR_END:
        return out
    current_seen = False
    for i, row in enumerate(grid):
        if not row or "&cr;" not in (row[0] or ""):
            continue
        lines = [re.sub(r"\s+", "", x) for x in row[0].split("&cr;")]
        if lines[0] in _CURRENT_MARKS and lines[0].endswith("말"):
            current_seen = True
        elif (current_seen and lines[0] in _PRIOR_MARKS and lines[0].endswith("말")
              and not any(x in _CURRENT_MARKS for x in lines[1:])
              and (not _MN105_STACKED_END_NEEDS_STACKED_VALUES
                   or any(c != row[0] and ("&cr;" in (c or "") or "\n" in (c or "").strip()) for c in row[1:]))):
            out.add(i)
    return out


# mn72 (c, 20221110000069 consolidated table 162): the last row of the '<전기>' block is printed '당기말' (with amounts). The loader's banner runs
# on until '<당기>'; here that row closed the block and the prior end balance was expected in the DB.
_MN72_BRACKETED_SPAN = True
# mn112 (2026-12-31, note missing_row, 안트로젠 20260515000044 separate table 84): the '<당분기>' block is printed first and
# the '<전기>' block last, its end row misprinted '당기말'. No '<당기>' row closes the span, so '당기말' ended the prior block
# and its balances were expected in the DB. With a bracketed current row above, the span runs to the end of the table.
_MN112_PRIOR_SPAN_TO_TABLE_END = True


def _bracketed_prior_spans(grid) -> set:
    """Rows from an amount-free bracketed prior row ('<전기>') down to the next amount-free bracketed current row ('<당기>')."""
    out: set = set()
    if not _MN72_BRACKETED_SPAN:
        return out
    start = None
    current_above = False
    for i, row in enumerate(grid):
        if not row or not re.match(r"\s*[<〈\[(（「『]", row[0] or "") or any(c and c.strip() and c != row[0] for c in row[1:]):
            continue
        word = _bare_marker(row[0])
        if word in _PRIOR_MARKS and start is None:
            start = i
        elif word in _CURRENT_MARKS:
            if start is not None:
                out.update(range(start, i))
                start = None
            current_above = True
    if (_MN112_PRIOR_SPAN_TO_TABLE_END and start is not None and current_above
            and not any(_opens_current_block(row) for row in grid[start + 1:])):
        out.update(range(start, len(grid)))
    return out


def _opens_current_block(row) -> bool:
    """mn112 - a row that starts with a current-period word and prints no amount ('당기', '당분기 변동액')."""
    return (bool(row) and re.sub(r"\s+|&cr;", "", row[0] or "").startswith("당")
            and not any(c != row[0] and _read_source_cell(c) is not None for c in row[1:] if c))


# mn70 (2026-12-26, R453): a roll-forward table printed as 전기초 / 전기말 / [당기초] / 당기말 balance rows. The machine had the same
# gap as the loader (no '전기초' marker; '전기말' ran on until '당기말'), so neither the loaded prior movements nor the missing current
# ones were ever reported.
_MN70_BALANCE_ROWS = True
_DASH_CELL = re.compile(r"^[-‐‑–—−0]+$")


# mn83 (졸스 20140303000298 table 106, 에스바이오메딕스 20190814001560 table 64, 온코크로스 20241107000217 table 28): two gaps of mn70 against
# the loader, both left a prior block open over the current rows, so the stored current table had no source (extra_table).
#   (a) behind a date column ('2013.03.31 | 전기말') the loader's label is '2013.03.31>전기말', which is no exact row marker.
#   (b) a date or a carry-forward word BESIDE the balance word ('당기초 | 2024년 01월 01일', '당기초 | 이월') is no item label.
_MN83_DATE_COLUMN_BALANCE = True
_CARRY_WORD = re.compile(r"^(?:전기)?이월$")


# mn113 (2026-12-31, note extra_table, 휴럼 20211115002419 table 70 / 피엔에이치테크 20180402000639 table 28): the '전기말' row prints
# a remark in the '비고' column, or repeats '전기말' in the merged cell beside it. Both were read as an item label of the row's
# own, so the prior end balance was not seen and the '전기초' block ran on over the current movements (the loader reads the
# label alone). Neither cell is an item label.
_MN113_REMARK_BESIDE_BALANCE = True


def _remark_columns(grid) -> set:
    """mn113 - grid columns headed '비고' in the top rows of the table (never the label column)."""
    return {j for row in grid[:3] for j, c in enumerate(row) if j and re.sub(r"\s+|&cr;", "", c or "") == "비고"}


def _balance_seq(grid) -> list:
    from fin2.extract import note_scope as ns
    seq = []
    remarks = _remark_columns(grid) if _MN113_REMARK_BESIDE_BALANCE else set()
    for i, row in enumerate(grid):
        raw = [c for c in row if c and c.strip()]
        dated = False
        while len(raw) > 1 and ns._DATE_TEXT.fullmatch(re.sub(r"\s+|&cr;", "", raw[0])):
            raw = raw[1:]                                       # a date column in front of the label
            dated = True
        cells = [c.replace("&cr;", "").strip() for c in raw]
        kind = ns.balance_row_kind(cells[0]) if cells else None
        if kind is None and raw and "&cr;" in raw[0] and any("&cr;" in c for c in raw[1:]):
            # a stacked row ('당기초&cr;대손상각비' | '2,605&cr;867'): the loader splits it, its first line opens the period.
            # A stacked prior END row is not read: its other lines may already be current movements.
            kind = ns.balance_row_kind(raw[0].split("&cr;")[0])
            if kind == ns.PRIOR_END:
                kind = None
            cells = [raw[0].split("&cr;")[0]] + [c.split("&cr;")[0].strip() for c in raw[1:]]
        if kind is None:
            continue
        rest = cells[1:]
        printed = [c for c in rest if _read_source_cell(c) is not None or _DASH_CELL.match(re.sub(r"\s+", "", c))
                   or (_MN92_SHARE_COUNT_CELL and _SHARE_COUNT_CELL.fullmatch(c.strip()))]     # mn92 (a)
        other = [c for c in rest if c not in printed]
        if _MN92_SHARE_COUNT_CELL and printed:                  # mn92 (a): a footnote mark '(주1)' is no item label
            other = [c for c in other if not _FOOTNOTE_MARK.fullmatch(c.strip())]
        if _MN113_REMARK_BESIDE_BALANCE and printed:            # mn113
            skip = {row[j].replace("&cr;", "").strip() for j in remarks if j < len(row) and row[j]}
            balance = re.sub(r"\s+", "", cells[0])
            other = [c for c in other if c not in skip and re.sub(r"\s+", "", c) != balance]
        if _MN83_DATE_COLUMN_BALANCE and printed:               # mn83 (b)
            other = [c for c in other if not (ns._DATE_TEXT.fullmatch(re.sub(r"\s+", "", c))
                                              or _CARRY_WORD.match(re.sub(r"\s+", "", c)))]
        if any(re.search(r"[가-힣A-Za-z]", c) for c in other):
            continue                                            # a header row or a row with an item label of its own
        # mn83 (a) - but a '합계' line right under the balance closes a PRIOR table (JYP 20200330003245 table 135, '2018-12-31 | 전기말'
        # / '합계'): the loader keeps that total, which is a prior amount, so it stays reported
        total_below = next((re.sub(r"\s+", "", c) for r in grid[i + 1:i + 2] for c in r if c and c.strip()), "").startswith("합계")
        exact = ns.row_marker(cells[0]) is not None and not (_MN83_DATE_COLUMN_BALANCE and dated and not total_below)
        seq.append((i, kind, bool(rest), exact))
    return seq


def _apply_balance_rows(grid, marks, out: set) -> set:
    from fin2.extract import note_scope as ns
    events = ns.balance_block_events(_balance_seq(grid))
    if not events:
        return out
    exact = dict(marks)
    res, state, after_only = set(), False, False
    for i, row in enumerate(grid):
        if i in exact:
            state, after_only = exact[i] == 1, False
        event = events.get(i)
        if event is not None:
            state, after_only = event == ns.BLOCK_OPEN, event == ns.BLOCK_ONLY_ROW
            if event == ns.BLOCK_ONLY_ROW:
                res.add(i)
                continue
        # mn71 (R453-b): '전기말 현재 보유중인 …' right under the prior end balance is the prior table's last row
        if state or (after_only and ns.held_at_prior_end(next((c for c in row if c and c.strip()), "").replace("&cr;", ""))):
            res.add(i)
    return res


def _label_like(a: str, b: str) -> bool:
    """mn34 (c) - two normalised row labels name the same line: equal, one contains the other (>= 2 characters),
    or character-bigram similarity >= 0.5. Generic total words never prove a pairing."""
    if not a or not b or _GENERIC_TOTAL.match(a) or _GENERIC_TOTAL.match(b):
        return False
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) >= 2 and short in long_:
        return True
    if len(a) < 2 or len(b) < 2:
        return False
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    return len(ga & gb) / len(ga | gb) >= 0.5


def _inner_label(label: str) -> str:
    """The innermost segment of a label, normalised the way the DB side normalises it (mn31 (b) / mn34 (b))."""
    return mb.norm((label or "").split(">")[-1])[:80]


def _stacked_lines(row, label: str):
    """mn12 - [(label_line, [(col, cell_line), ...]), ...] when `row` is an R296 stacked row, else None. The label
    cell has 3+ lines, every other non-empty cell has exactly as many lines (empty lines count), and each of
    those cells prints an amount on some line; any other shape is left to the single-line reading."""
    if not label or _CR not in label:
        return None
    labs = label.split(_CR)
    n = len(labs)
    # mn44: a TWO-line stacked row whose second label line is a bracketed remark ('설비자산&cr;(국고보조금)' with cells
    # '389,140&cr;(1,322)') is split into two rows by the loader like a 3+ line one; the source side read only the first line
    two_line = _MN44_TWO_LINE_BRACKET and n == 2 and labs[1].strip().startswith("(")
    # mn45: the loader splits ANY two-line stack (R304), not only a bracketed second line: '토지&cr;정부보조금' with cells
    # '9,002,859&cr;(3,722)' is two rows; a lone '-' cell prints no amount and is skipped (R304)
    if _MN45_TWO_LINE_ANY and n == 2 and labs[0].strip() and labs[1].strip():
        two_line = True
    if n < 3 and not two_line:
        return None
    cols = []
    for col, cell in enumerate(row):
        if not cell or cell == label:
            continue
        if _MN45_TWO_LINE_ANY and all(x.strip() in ("-", "") for x in cell.split(_CR)):
            continue                              # '-' or '-&cr;-': no amount on either line
        lines = cell.split(_CR)
        if len(lines) != n:
            return None
        if not any(_read_source_cell(x.strip()) is not None for x in lines):
            # mn48: number-shaped lines that read as no amount ('1,936' looks like a year) still belong to the stack;
            # the loader splits the row line by line whatever the values are
            if not (_MN48_NUMLIKE_LINES and all(_NUMLIKE_LINE.match(x.strip()) for x in lines)):
                return None
        cols.append((col, lines))
    if not cols:
        return None
    return [(labs[j], [(col, ls[j].strip()) for col, ls in cols]) for j in range(n)]


_MN86_INNER_LABEL_STACK = True
_MN90_INNER_NUMLIKE = True


def _inner_stacked_lines(row):
    """mn86 - a stacked row whose per-line names are NOT in the first text cell
    ('(주)프라이맥스' | '금융리스 및&cr;일반대출' | 'A은행&cr;B은행&cr;C은행' | '상환일&cr;까지' | '1,000&cr;2,000&cr;3,000').
    Narrow shape: every cell that prints an amount has the same n >= 3 lines, all of them amounts, and a text cell
    before them has exactly n non-empty lines. Cells with another line count are wrapped text."""
    amount_cols, n, first = [], 0, None
    single = []          # mn90: one-line amounts beside the stack ('9,628,608' | '기업구매자금&cr;무역금융&cr;…') stay on the row's own label (R296-c)
    for col, cell in enumerate(row):
        if not cell:
            continue
        lines = [x.strip() for x in cell.split(_CR)]
        read = [_read_source_cell(x) if x else None for x in lines]
        if all(v is None or v == mc._EMPTY for v in read):
            continue
        printed = [x for x in lines if x]
        if _MN90_INNER_NUMLIKE and len(printed) == 1:        # also padded with blank lines: '&cr;9,798,593&cr;'
            single.append((col, printed[0]))
            continue
        # mn90: '2,039' reads as a year (None) but is a number-shaped line of the stack, as in mn48
        if len(lines) < 3 or (n and len(lines) != n) or any(
                v is None and not (_MN90_INNER_NUMLIKE and _NUMLIKE_LINE.match(x)) for x, v in zip(lines, read)):
            return None
        n, first = len(lines), col if first is None else first
        amount_cols.append((col, lines))
    if not amount_cols:
        return None
    for col in range(first - 1, -1, -1):
        labs = [x.strip() for x in (row[col] or "").split(_CR)]
        if len(labs) == n and all(labs):
            base = [(next((c for c in row if c), ""), single)] if single else []
            return base + [(labs[j], [(c, ls[j]) for c, ls in amount_cols]) for j in range(n)]
    return None


def _stacked_line_pairs(row, prior_cols) -> list:
    """mn104 - [(amount, line name)] of a source row: line k of a multi-line amount cell, named by line k of a text cell
    to its left that has the same number of lines. Prior-period columns give no pair."""
    out = []
    names: list[list[str]] = []          # line lists of the multi-line cells seen so far, left to right
    for col, cell in enumerate(row):
        if not cell or _CR not in cell:
            continue
        lines = [x.strip() for x in cell.split(_CR)]
        if col not in prior_cols:
            for k, line in enumerate(lines):
                v = _read_source_cell(line) if line else None
                if v is None or v == mc._EMPTY or abs(v) < MIN_AMOUNT:
                    continue
                # the nearest cell on the left that names this line
                lab = next((ls[k] for ls in reversed(names) if len(ls) == len(lines)
                            and re.search(r"[가-힣A-Za-z]", ls[k]) and _read_source_cell(ls[k]) is None), None)
                if lab:
                    out.append((v, _inner_label(lab)))
        names.append(lines)
    return out


_SPLIT_DIGITS = re.compile(r"^[\d,()\-\s]+$")
_DOT_GROUPED = re.compile(r"^(\(?-?)(\d{1,3}(?:[.,]\d{3})+)(\)?)$")
_DECIMAL_CELL = re.compile(r"^\(?-?(\d{1,3}(?:,\d{3})*\.\d+|\d+\.\d+)원?\)?$")   # mn35: also '6928.76' (no grouping)
_PAREN_MINUS = re.compile(r"^\(-\d{1,3}(?:,\d{3})*\)$")
_TRAILING_DOT = re.compile(r"^[(\-]*\d{1,3}(?:,\d{3})+\.\)?$")


def _is_wrapped_ordinal_label(cell: str) -> bool:
    """mn118 - '2<newline>우선주...': a label text, although `parse_amount` reads its leading ordinal."""
    return bool(_MN118_WRAPPED_ORDINAL_LABEL and _WRAPPED_ORDINAL_LABEL.match(cell.strip()))


def _read_source_cell(cell: str):
    """mn11 - `_read_amount` of a source cell, else of what the loader reads from it: the first amount in front
    of an R294 tail, or a number whose digits are split by white space (R150 / `parse_amount`)."""
    if not cell:
        return _read_amount(cell)
    if _is_wrapped_ordinal_label(cell):
        return None                              # mn118: a label wrapped after its ordinal, no amount 2
    if _MN47_NEWLINE_SPLIT and "\n" in cell and re.fullmatch(r"[\d,()\-]+(?:\s*\n\s*[\d,()\-]+)+", cell.strip()):
        joined47 = re.sub(r"\s*\n\s*", " ", cell.strip())     # mn47: a real line break inside the digits ('2\n0,785,058' = 20,785,058)
        if _read_source_cell(joined47) not in (None, mc._EMPTY) and _read_source_cell(joined47) != _read_source_cell(joined47.split(" ")[0]):
            cell = joined47                     # only when the joined text is one valid number; two stacked numbers stay as they were
    if _MN63_STACKED_INPUT_CELL and _STACKED_INPUT_CELL.match(cell):
        return None                              # mn63: '1,685원&cr;36.9%&cr;0.49%~1.11%' stacks unlike inputs (price / volatility / rates): no amount cell
    pair = _read_pair(cell)                      # mn34 (d): 'A (B)' reads A, like the DB side
    if pair is not None:
        return pair
    from fin2.extract.report_lines import parse_amount as rl_parse, split_amount_with_tail
    if _MN82_EXPONENT_CELL and _EXPONENT_CELL.fullmatch(cell):
        exp = rl_parse(cell)                     # mn82: read exponent notation like the loader
        return int(exp) if exp and exp == int(exp) else None
    if _CR in cell and re.fullmatch(r"[\d,()\-]+(?:&cr;[\d,()\-]+)+", cell):
        cell = cell.replace(_CR, "\n")          # mn18: digits split by a line break inside one cell
    if _WS.search(cell) and _SPLIT_DIGITS.match(cell):
        joined = rl_parse(cell)                  # mn13: the joined reading comes first, like the loader
        if isinstance(joined, (int, float)) and joined == int(joined) and joined != 0 and not _is_year(int(joined)):
            return int(joined)
    v = _read_amount(cell)
    if v is not None:
        return v
    if _TRAILING_DOT.match(cell) or _PAREN_MINUS.match(cell):                # mn14: one stray trailing dot, read like the loader
        joined = rl_parse(cell)
        if isinstance(joined, (int, float)) and joined == int(joined) and joined != 0 and not _is_year(int(joined)):
            return int(joined)
    first = split_amount_with_tail(cell)
    if first:
        return _read_amount(first)
    if _MN88_STRAY_TAIL:
        per_share = _UNGROUPED_WON_PER_SHARE.fullmatch(cell.strip())
        if per_share:
            return _read_amount(per_share.group(1))
        trimmed = _STRAY_TAIL.sub("", cell)
        if trimmed != cell:
            return _read_source_cell(trimmed)
    return None


_RAW_CAP = 64                                  # note_lines.value_raw is stored cut at 64 characters


def _multi_print(text: str) -> str:
    """mn77 - the print without white space when it holds two or more grouped amounts, else ''."""
    text = (text or "").replace(_CR, " ")
    return re.sub(r"\s+", "", text) if len(_MN77_GROUPED.findall(text)) >= 2 else ""


def _same_multi_print(raw: str, prints: set) -> bool:
    """mn77 - the stored value_raw is one of the source prints (a print cut at _RAW_CAP matches by its start)."""
    key = _multi_print(raw)
    if not key:
        return False
    cut = len(raw) >= _RAW_CAP - 1              # the cut may leave a trailing blank that was stripped
    return any(p == key or (cut and p.startswith(key)) for p in prints)
_TRAILING_ITEM = re.compile(r"\(?(?:[A-Z]{2,4}|(?:US|U)?[$＄￥¥€£])?\s*[\d,.\-]*\)?$")


def _read_db_raw(raw: str):
    """mn9 - `_read_amount` of a stored value_raw, else of its first amount when what follows is only a
    currency / symbol / dash tail (R294 `split_amount_with_tail`)."""
    if _MN29_DB_SPLIT_DIGITS and _WS.search(raw) and re.fullmatch(r"[\d,\s]+", raw):
        # mn29: a stored value_raw whose digits are split by line breaks ('6,6\n2\n9', '2,673,650\n,\n001': a narrow
        # printed column) is read like the source side reads the same cell (mn13/mn18), not as its first piece
        joined = _read_source_cell(raw)
        if joined is not None:
            return joined
    if _MN63_BRACKET_LINES_RAW and re.fullmatch(r"\(\s*[\d,]+\s*\)", raw.strip()) and _WS.search(raw):
        # mn63 (해성옵틱스 20210817001470 table 43): a stored value_raw '(\n1,279,264\n)' (a bracketed negative printed on three
        # lines, kept as text because its column is read as non-monetary) is the same amount the source side reads
        joined63 = _read_source_cell(raw)
        if joined63 is not None:
            return joined63
    if _MN101_DB_SPLIT_GROUPED and is_split_grouped_amount(raw):
        # mn101: one grouped amount broken inside its digits or brackets ('(45,36\n\n7)', '(2,12\n5\n)', '(6\n,376)') and
        # kept as text is read like the source side reads the same cell, not as None or its first piece ('(6' -> -6)
        joined101 = _read_source_cell(raw)
        # only small amounts: from _MN68_LONE_AMOUNT on, the skipped-cell route already identifies the cell (mn76)
        if joined101 is not None and abs(joined101) < _MN68_LONE_AMOUNT:
            return joined101
    v = _read_amount(raw)
    if v is not None:
        return v
    pair = _read_pair(raw)                       # mn34 (d): the printed 'A (B)' of a value_raw reads A
    if pair is not None:
        return pair
    if _MN28_PAREN_JOINED:
        # mn28: a two-line cell whose line break was joined away ('227,478(816)', the loader stores no value for it)
        # is read by its first amount, like the same cell with the line break kept ('13,985\n(1,145)')
        m = _PAREN_JOINED.fullmatch(raw.strip())
        if m:
            return _read_amount(m.group(1))
    if _MN42_MULTI_AMOUNT_RAW and _MULTI_AMOUNT_RAW.fullmatch(raw.strip()):
        return _read_amount(raw.split()[0])
    from fin2.extract.report_lines import is_broken_ungrouped_cell
    if is_broken_ungrouped_cell(raw):
        # mn115: an R505 print-only cell reads like the source cell. The loader folds the line break of
        # '159 475 (INR 9,538)' into spaces, so that shape is read from its two digit pieces.
        spaced = re.match(r"(\()?(\d{1,3}) (\d{3})\)?\s*\(", raw.strip())
        if spaced:
            value = int(spaced.group(2) + spaced.group(3))
            return -value if spaced.group(1) else value
        return _read_source_cell(raw)
    from fin2.extract.report_lines import split_amount_with_tail
    first = split_amount_with_tail(raw)
    if not first and len(raw) >= _RAW_CAP:
        # mn10: the loader stores value_raw cut at 64 characters, so the last tail item can be half
        # printed ('...CNY 28,500,000EUR 8' for 'EUR 89,931'); drop that item and read the rest
        first = split_amount_with_tail(_TRAILING_ITEM.sub("", raw))
    if not first and _MN88_STRAY_TAIL and _STRAY_TAIL.search(raw):
        return _read_source_cell(raw)            # mn88: a stored print '85,520,' reads like the source cell
    return _read_amount(first) if first else None


def _read_dot_grouped(cell: str, row_digits: set):
    """mn15 - R158: a dot-grouped cell is the integer of the comma-grouped cell that prints the same digits in the row."""
    m = _DOT_GROUPED.match(cell)
    if not m or "." not in m.group(2):
        return None
    digits = re.sub(r"\D", "", m.group(2))
    if digits not in row_digits:
        return None
    v = int(digits)
    return None if v == 0 or _is_year(v) else (-v if m.group(1) or m.group(3) == ")" else v)


def _is_year(v: int) -> bool:
    return 1900 <= abs(v) <= 2100


_MN24_BLANK_LABEL = True
_MN31_BLANK_LABEL_LIMIT = True       # R375: no missing-cell finding from a blank-first-cell source row
_MN87_BREAK_ONLY_LABEL_IS_BLANK = True
_MN87_BREAK_IN_HEADER_IS_SPACE = True
_MN31_LABEL_VALUE_ELSEWHERE = True   # amount + label printed in another table of the basis: not missing
_GENERIC_TOTAL = re.compile(r"^(합계|소계|총계|계|total)$", re.I)
_MN25_AMOUNT_IN_LABEL = True
_MN28_PAREN_JOINED = True
_MN29_DB_SPLIT_DIGITS = True
_MN30_DOT_GROUPED_FIRST = True
_PAREN_JOINED = re.compile(r"(-?\d{1,3}(?:,\d{3})+)\(\d{1,3}(?:,\d{3})*\)")


_TOTAL_WORD = re.compile(r"^(합\s*계|소\s*계|총\s*계|계)$")


def _blank_label_flags(tb, grid_filled) -> list:
    """mn31 / R375: per row of the rowspan-filled grid, True when the CURRENT loader drops the row for want of a
    label. Not a limit (False): a row with text in the label area besides the first cell (R295, the label area =
    the first `offset` columns of `_grid_header_split`) or with a total word in a value cell (R295-b) - the loader
    labels and loads those, so a missing cell of such a row is a real miss (often a filing loaded before R295)."""
    try:
        from fin2.extract.report_lines import _grid_header_split
        offset = _grid_header_split(tb)[2] or 1
    except Exception:
        offset = 1
    out = []
    # mn87 (20170331005062 consolidated table 131, 20171114002055 separate table 30): an unlabeled total row prints '&cr;' as its first
    # cell. The loader reads that as blank and drops the row (R375); here it counted as a label and every amount was reported missing.
    for r in _blank_break_only_cells(grid_filled) if _MN87_BREAK_ONLY_LABEL_IS_BLANK else grid_filled:
        flag = bool(r and not r[0] and any(r[1:]))
        if flag and any(c and mc.parse_amount(c) is None and _read_source_cell(c) is None
                        for c in r[1:offset]):
            flag = False                                    # R295: a text cell in the label area
        if flag and any(_TOTAL_WORD.match(c.strip()) for c in r[1:]):
            flag = False                                    # R295-b: a total word in a value cell
        out.append(flag)
    return out


_MN32_MAX_HEADER_ROWS = 6


def _is_data_amount(cell: str) -> bool:
    """A cell that makes its row a data row (mn32): a readable amount of at least MIN_AMOUNT that is no bare year.
    ('2018\n.6.30', '2018.6.30' in a header row must not end the header.)"""
    v = _read_source_cell(cell)
    return v is not None and abs(v) >= MIN_AMOUNT and not _is_year(abs(v))


# mn72 (2026-12-27, R455, 20240321000993 consolidated table 57): one '<전기>' cell over the full table width, right under the column
# header, opens the prior ROW block that a later '<당기>' row closes. Copied into every column of the filled grid it read as a header level,
# so every column was prior and the loaded current rows had no source table (extra_table).
_MN72_FULL_WIDTH_PRIOR_BANNER = True


def _bare_marker(cell: str) -> str:
    from fin2.extract.note_scope import _SEG_BRACKETS
    text = re.sub(r"[:：]+$", "", re.sub(r"\s+|&cr;", "", cell or "")).rstrip(">〉")      # '>' is a path separator, not in _SEG_BRACKETS
    return re.sub(r"[:：]+$", "", _SEG_BRACKETS.sub("", text))


def _bracket_prefix_banner(row) -> int | None:
    """mn73 - 0/1 for a row whose only printed text (copies count once) is '(전기말) <item>' / '(당기말) <item>', None for any other
    row. A prior row is read the way the loader reads it (R417 body_period_banner, including its length limit). A current row is
    current whatever the loader does (it reads no '(당기말) <item>' banner), so rows it drops below one are still reported."""
    if not _MN73_BRACKET_PREFIX_BANNER:
        return None
    texts = [c for c in row if c and c.strip()]
    if not texts or len(set(texts)) != 1:
        return None
    text = re.sub(r"\s+|&cr;", "", texts[0])
    if not _BRACKET_PREFIX_BANNER.match(text):
        return None
    return 0 if text[1] == "당" else _body_period_banner(text, ())


def _is_full_width_prior_banner(row) -> bool:
    if _MN88_BANNER_WITH_BLANK_CELLS and len(row) > 1 and row[0] and row[0] == row[1]:
        row = [c for c in row if c and c.strip()]            # mn88: a colspan copy that leaves trailing cells blank
    return len(row) > 1 and len(set(row)) == 1 and (_bare_marker(row[0]) in _PRIOR_MARKS or _bracket_prefix_banner(row) == 1)


def _is_current_marker_row(row) -> bool:
    """The first cell is a current-period marker and the row prints nothing else (blank cells or copies of that cell)."""
    return (bool(row) and (_bare_marker(row[0]) in _CURRENT_MARKS or _bracket_prefix_banner(row) == 0)
            and not any(c and c.strip() and c != row[0] for c in row[1:]))


# mn78 (2026-12-27, 나노신소재 20250321001428 consolidated table 63, 현대퓨처넷 20210317001268 table 21): a roll-forward table whose first
# body row is one full-width '전기초' banner and whose current block opens with '당기초' / '당기 변동액'. mn72 knew only the exact period words
# on both sides, so the banner stayed a header level, every column read as prior and the loaded current rows had no source table
# (extra_table). The loader reads both as period banners (R417 / R457); the machine now does the same.
_MN78_BANNER_WORDS = True


def _is_full_width_prior_banner_row(row) -> bool:
    """mn78 - one printed cell over the whole table width that the loader reads as a prior-period banner ('전기초', '전기 변동액')."""
    return _MN78_BANNER_WORDS and len(row) > 1 and len(set(row)) == 1 and _body_period_banner(row[0], ()) == 1


def _is_current_banner_row(row) -> bool:
    """mn78 - a row whose only printed text (copies count once) the loader reads as a current-period banner."""
    texts = {c for c in row if c and c.strip()}
    if len(texts) != 1:
        return False
    text = next(iter(texts))
    return (_MN78_BANNER_WORDS and _body_period_banner(text, ()) == 0) or _term_banner(text) == 0     # mn79


def _is_spanned_dash_balance_row(row) -> bool:
    """mn74 - a row whose printed cells beside the (colspan-copied) lead cell are dashes only: a balance row without an amount."""
    if not _MN74_SPANNED_DASH_BALANCE_ROW:
        return False
    others = [c for c in row[1:] if c and c.strip() and c != row[0]]
    return bool(others) and all(_DASH_CELL.match(re.sub(r"\s+|&cr;", "", c)) for c in others)


def _names_prior_column(row) -> bool:
    """mn91 - a row led by a period word whose OTHER cells name a prior period ('당기말 | 당반기말 | 전기말', the lead cell
    copied down by rowspan) names the columns: it is a header row, not a marker row of the body (대림통상 20200814002369)."""
    return any(c != row[0] and re.sub(r"[\s:：]+", "", c or "") in _PRIOR_MARKS for c in row[1:])


def _prior_columns(grid, current_no: int | None = None) -> set:
    """Column positions whose header path names the prior period (mn32 / R411). Header rows = the rows
    before the first row that prints an amount; with no such row nothing is dropped (errs toward
    'missing', never toward hiding a cell)."""
    if not _MN32_DROP_PRIOR_COLUMNS or not grid:
        return set()
    from fin2.extract.note_scope import period_rank, prior_columns_under_current_header, term_guard
    head = []
    for i, row in enumerate(grid[:_MN32_MAX_HEADER_ROWS]):
        # mn91: a first line holding one number copied across the whole width ('28,319,738,027', 광명전기 20151113000313
        # table 138) is a title, not data: the column headers follow it
        if _MN91_PERIOD_HEADER and not head and len(row) > 2 and len(set(row)) == 1 and _is_data_amount(row[0]):
            continue
        if any(_is_data_amount(c) for c in row[1:]):
            break
        if _MN72_FULL_WIDTH_PRIOR_BANNER and _is_full_width_prior_banner(row) and any(_is_current_marker_row(r) for r in grid[i + 1:]):
            continue
        # a current MARKER row below a banner of mn72's own exact words ('<전기>' ... '<당기>') stays mn72's case
        if _is_full_width_prior_banner_row(row) and any(
                _is_current_banner_row(r) or (not _is_full_width_prior_banner(row) and _is_current_marker_row(r))
                for r in grid[i + 1:]):
            continue
        # mn50: a row led by an exact row marker ('전기말') is a data row, not a header row (its text must not name a column)
        # mn63: a banner row whose lead cell is repeated by the next cell ('당기말 | 당기말 | 당기말 | 당기말 | 전기말 | ...',
        # a colspan copied across the grid) is a header row, not a marker row (a marker row is followed by its own cells)
        # mn85: a lead cell repeating the header row above ('당분기 | 회사명 | ...' spanning the header rows with rowspan, the
        # filled grid copies it down) is that same header cell, not a marker row of the body
        if (_MN50_MOVEMENT_TABLE and head and re.sub(r"[\s:：]+$", "", re.sub(r"\s+", "", row[0] if row else "")) in (_PRIOR_MARKS | _CURRENT_MARKS)
                and not (_MN85_COPIED_STUB_HEADER and row[:2] == head[-1][:2])
                and not (_MN91_PERIOD_HEADER and _names_prior_column(row))
                and (not (_MN63_SPANNED_BANNER_IS_HEADER and len(row) > 1 and row[0] == row[1])
                     or _is_spanned_dash_balance_row(row))):
            break
        head.append(row)
    if not head:
        return set()
    width = max(len(r) for r in head)
    paths = [">".join(r[col] for r in head if col < len(r) and r[col]) for col in range(width)]
    if _MN87_BREAK_IN_HEADER_IS_SPACE:      # mn87: '&cr;전   기   말' (네패스 20190814001975 table 135) names the prior period
        paths = [p.replace("&cr;", " ") for p in paths]
    guard = term_guard(paths, current_no)                # mn79 / R462: a current column misprinted as '(전)'
    return ({col for col, path in enumerate(paths) if period_rank(path, guard) == 1}
            | prior_columns_under_current_header(dict(enumerate(paths))))                # mn100


_R416_LEGACY_SOURCE = True          # mn33 / R416 switch (off = the section TITLE test alone, as before)
_STATEMENT_TITLE_RE = re.compile(r"^(?:연결)?(?:재무상태표|포괄손익계산서|손익계산서|현금흐름표|자본변동표|대차대조표)제\d+기")


def _legacy_zone_tables(root) -> list:
    """[(basis, table)] of an old-layout document: `XI. 재무제표 등` holds the statements AND the notes, the note
    zones open at printed marker lines (the same reading as `fin2/extract/legacy_notes.py`, written on the
    independent HTML tree). A statement table (`연결 재무상태표 제 37 기 ...`) is no note table."""
    from fin2.extract import legacy_notes as ln

    out: list = []
    elements: list = []                     # mn84: (TAG, element) of the section, the shape `legacy_notes` reads
    inside = False
    for el in root.iter():
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if tag.startswith("section"):
            t = el.find("title")
            norm = re.sub(r"\s+", "", re.sub(r"^\s*[IVXⅠ-Ⅻ\d]+\s*[.．]\s*", "", mc._text(t) if t is not None else ""))
            if inside and norm != "재무제표등":
                break
            inside = norm == "재무제표등"
            continue
        if not inside or tag not in ("p", "title", "span", "table"):
            continue
        anc = el.getparent()
        nested = False
        while anc is not None:
            if isinstance(anc.tag, str) and anc.tag.lower() == "table":
                nested = True
                break
            anc = anc.getparent()
        if nested:
            continue
        elements.append((tag.upper(), el))
    clean = lambda t: t.replace("&cr;", " ")                                         # noqa: E731
    closing, ignored = ln.reference_marks(elements, clean) if _MN125_REFERENCE_CLOSES_ZONE else (set(), set())
    current = referred = None
    for upper_tag, el in elements:
        tag = upper_tag.lower()
        if id(el) in ignored:
            referred = ln.ignored_marker_kind(" ".join(clean("".join(el.itertext())).split())) or referred
            continue
        txt = " ".join("".join(el.itertext()).split())
        # mn36: the printed line breaks '&cr;' are no text; '&cr;나. 연결재무제표 주석&cr;' is the marker '나. 연결재무제표 주석'
        marker_txt = " ".join(txt.replace("&cr;", " ").split())
        if id(el) in closing:
            referred = ln._marker_kind(marker_txt) or current or referred
            current = None
            continue
        if tag == "table":
            if len(txt) <= ln._MARKER_MAX_LEN and marker_txt and ln._is_note_marker(marker_txt):
                current = ln._marker_kind(marker_txt)
                continue
            if current is not None and not _STATEMENT_TITLE_RE.match(re.sub(r"\s+", "", txt)[:40]):
                out.append(("consolidated" if current == ln.SEC_CONSOL_NOTE else "separate", el))
            continue
        if marker_txt and ln._is_note_marker(marker_txt) and not ln.is_note_word_fragment(tag, el, marker_txt):   # mn124
            current = ln._marker_kind(marker_txt)
        elif current is None and referred is not None and tag in ("p", "title") and ln.reopens_notes(marker_txt):
            current = referred
    # mn95: like the loader, only a SHORT line is a zone marker. Without one the walk above may still have opened a
    # LATE zone at a sentence that quotes the notes ('당사는 재무제표에 대한 주석 11에서 설명하는 바와 같이 ...'), and the
    # note tables in front of it, which the loader reads through the implicit zones, had no source. They are ADDED to
    # what the walk found (never replace it: the implicit zones find nothing in many of these documents).
    sentence_opened = _MN95_SENTENCE_IS_NO_MARKER and bool(out)
    if _MN122_REFERENCE_OPENS_NOTHING and out and ln.only_referred(elements, clean=lambda t: t.replace("&cr;", " ")):
        out = []                                # mn122 (R516): the walk above opened at '주석은 첨부된 검토보고서를 참조 ...'
    if (not out or sentence_opened) and _MN84_IMPLICIT_ZONES and ln._R416C_IMPLICIT_ZONES \
            and not ln._has_note_marker(elements, skip=closing | ignored):
        # mn84: no statement table ids here; the loader's title test closes a zone, the data table check is below
        # only a real note opening ('일반 사항', '작성기준', '회계정책') opens a zone here, never the loader's generic
        # numbered heading: that one also opens on '대손충당금 설정현황', whose tables are no financial-statement notes
        # mn95: a document the sentence had opened has notes (감성코퍼레이션 20140814000438 opens on a plain numbered
        # heading only); when the strict openers find nothing there, read it with the loader's generic opener
        for generic in (False, True) if sentence_opened else (False,):
            found = []
            for kind, tables in ln._implicit_zones(elements, set(), clean=lambda t: t.replace("&cr;", " "),
                                                   generic=generic).items():
                basis = "consolidated" if kind == ln.SEC_CONSOL_NOTE else "separate"
                found += [(basis, el) for el, _ in tables
                          if not _STATEMENT_TITLE_RE.match(re.sub(r"\s+", "", " ".join(el.itertext()))[:40])]
            if found:
                break
        walked = {id(el) for _, el in out}
        order = {id(el): i for i, (_, el) in enumerate(elements)}
        out = sorted(out + [x for x in found if id(x[1]) not in walked], key=lambda x: order.get(id(x[1]), 0))
    return [x for x in out if not ln.is_debt_form_table(x[1])] if _MN125_REFERENCE_CLOSES_ZONE else out


def load_source_tables(path: str) -> tuple[list[SrcTable], bool]:
    from parser.xml.dart_xml_parser import _join_span_split_amount
    root = mb.parse_source_root(path, _join_span_split_amount if _MN128_SPAN_SPLIT_AMOUNT else None)     # mn128
    els = list(root.iter("table"))              # keep the element proxies alive: id() stays stable
    out: list[SrcTable] = []
    seen: set = set()
    found = False
    zone: list[tuple[str, object]] = []
    for sec in root.iter():
        if not (isinstance(sec.tag, str) and sec.tag.lower().startswith("section")):
            continue
        t = sec.find("title")
        title = mb.norm(mc._text(t)) if t is not None else ""
        if "주석" not in title or "재무제표" not in title:
            continue
        found = True
        basis = "consolidated" if "연결" in title else "separate"
        for tb in sec.iter("table"):
            if id(tb) in seen:
                continue
            seen.add(id(tb))
            zone.append((basis, tb))
    if not found and _R416_LEGACY_SOURCE:
        zone = _legacy_zone_tables(root)            # R416: old-layout document, note zones are printed marker lines
        found = bool(zone)
    from fin2.extract.note_scope import current_term_no
    grids = [mb._own_grid(tb, clean=_clean, copies=True) for _, tb in zone]
    current_no = current_term_no([c for row in g[:_MN32_MAX_HEADER_ROWS] for c in row if c] for g in grids)     # mn79
    for (basis, tb), grid_filled in zip(zone, grids):
        st = SrcTable(idx=len(out), basis=basis)
        # mn31 / R375: a row is a blank-label row when its first cell is blank EVEN with the rowspan-inherited
        # cells filled in (an inherited label cell is a label: R166 loads the row). Row-aligned flags.
        blank_flags = _blank_label_flags(tb, grid_filled)
        prior_cols = _prior_columns(grid_filled, current_no)         # mn32
        # mn39: the block marker is read from the OWN grid (a rowspan-covered cell stays empty): in the filled grid a
        # '전기' row under a rowspan category ('판매보증충당부채' | '당분기' / '전기') leads with the copied category, so the
        # marker was never seen and the row (which the loader drops, R411-c) was expected as a missing_row
        # mn107 (R495): the period is printed in a cell beside the name ('X | 당기' / 'X | 전기'), the loader's own
        # function. Those rows are prior one by one: the own grid reads the '전기' under the rowspan name as a block
        # marker that no '당기' row (led by its name) ever closes, so every entity after the first one was dropped
        period_rows = _period_cell_prior_rows(grid_filled) if _MN107_PERIOD_CELL_ROWS else {}
        marker_grid = (mb._own_grid(tb, clean=_clean, copies=False) if _MN39_OWN_GRID_MARKER
                       else [list(r) for r in grid_filled])
        if period_rows and len(marker_grid) == len(grid_filled):
            pair_rows = _blank_prior_pair_rows(grid_filled)      # mn110
            for i, k in period_rows.items():
                if k < len(marker_grid[i]) and (i in pair_rows or not (
                        _MN109_BLANK_LABEL_REPEAT and _MN89_REPEATED_PERIOD_HEADER
                        and _repeated_header_banner(marker_grid, i) is not None)):      # mn109
                    marker_grid[i][k] = ""                  # the word of this row opens no block
        prior_rows = (_prior_block_rows(marker_grid) | set(period_rows)      # mn34 (a)
                      | _period_pair_prior_rows(grid_filled)                 # mn123 (R517)
                      | _period_total_prior_rows(grid_filled))               # mn127 (R530)
        for copies, target in ((False, st.amounts), (True, st.alt_amounts)):
            grid = mb._own_grid(tb, clean=_clean, copies=copies)
            flags_ok = len(grid) == len(blank_flags)
            for row_no, row in enumerate(grid):
                if row_no in prior_rows:
                    if not copies:                       # mn38: remember what was dropped as prior period
                        for c in row:
                            v0 = _read_source_cell(c) if c else None
                            if v0 is not None and abs(v0) >= MIN_AMOUNT:
                                st.prior_valueset[v0] += 1
                    continue                             # mn34 (a): 전기 row block, the loader keeps 당기 only (R411)
                # mn24: the loader drops a row whose own label cell is empty (user decision 2026-11-06:
                # per-bank detail rows under a blank '구분' cell are not loaded)
                if (_MN24_BLANK_LABEL and copies and row and not row[0] and any(row[1:])
                        and not (_MN99_LOADED_BLANK_FIRST_ROW and flags_ok and not blank_flags[row_no])):
                    continue
                blank_row = bool(flags_ok and blank_flags[row_no])        # mn31 / R375
                # mn22: a cell the loader reads as an amount ('1,500,000 USD 4,000,000') is no label
                label = next((c for c in row if c and (mc.parse_amount(c) is None or _is_wrapped_ordinal_label(c))   # mn118
                              and _read_source_cell(c) is None), "")
                if _MN40_STUB_CODE_LABEL and row and _STUB_CODE.match(row[0] or "") and len(row) > 2:
                    label = row[0]              # mn40: a bare-digit code in the leading cell is the row label
                # mn21: the 주당 test reads the innermost text cell, like the DB side
                # (the last text cell BEFORE the first amount: a trailing remark column is no label)
                inner = []
                for c in row:
                    if (c and (mc.parse_amount(c) is None or _is_wrapped_ordinal_label(c)) and not _WON_PER_SHARE_CELL.search(c)   # mn118
                            and not (_MN116_WRAPPED_AMOUNT_IS_NO_LABEL and _read_source_cell(c) is not None)        # mn116
                            and not (_MN58_NOTE_REF_CELL and _NOTE_REF_CELL.fullmatch(c.strip()))):   # mn57: '446원/주' is an amount cell, no label
                        inner.append(c)
                    elif c and _read_source_cell(c) is not None:
                        break
                ps_label = inner[-1] if inner else label
                if _MN104_STACKED_LINE_TWIN and not copies:
                    st.line_pairs.update(_stacked_line_pairs(row, prior_cols))
                stacked = _stacked_lines(row, label)
                if not stacked and _MN86_INNER_LABEL_STACK:
                    stacked = _inner_stacked_lines(row)
                if stacked:
                    for lab_line, items in stacked:
                        for col, line in items:
                            if col in prior_cols:
                                continue
                            v = _read_source_cell(line)
                            if v is None or abs(v) < MIN_AMOUNT or _PER_SHARE.search(lab_line):
                                continue
                            target.append((v, mb.norm(lab_line)[:80], col, blank_row))
                    continue
                row_digits = {re.sub(r"\D", "", c) for c in row if c and "." not in c and _read_source_cell(c) is not None}
                for col, cell in enumerate(row):
                    if not cell or cell == label:
                        continue
                    if col in prior_cols:
                        if not copies:                   # mn38
                            v0 = _read_source_cell(cell)
                            if v0 is not None and abs(v0) >= MIN_AMOUNT:
                                st.prior_valueset[v0] += 1
                        continue
                    v = _read_source_cell(cell)
                    if _MN30_DOT_GROUPED_FIRST and v is not None and "." in cell:
                        # mn30: '4,000.000' beside '4,000,000' in the row is the dot-grouped print of 4,000,000 (R158),
                        # not the decimal 4,000.000
                        dv = _read_dot_grouped(cell, row_digits)
                        if dv is not None:
                            v = dv
                    if v is None:
                        v = _read_dot_grouped(cell, row_digits)
                    if v is None and not _PER_SHARE.search(ps_label):
                        v = _read_decimal_won_unit(cell)    # mn75: both passes
                    if v is None and _MN46_RATE_TAIL and cell.rstrip().endswith("원") and not _PER_SHARE.search(ps_label):
                        m46 = _DECIMAL_CELL.match(_RATE_TAIL.sub("", cell))
                        if m46:                     # mn46: both passes - the loader stores the ROUND_HALF_UP integer of '1,161.20원/1USD'
                            v = int(Decimal(m46.group(1).replace(",", "")).to_integral_value(rounding=ROUND_HALF_UP))
                    if v is None and copies and not _PER_SHARE.search(ps_label):
                        # mn46: '1,161.20원/1USD' (an exchange rate with a unit tail) is read as 1,161.20 like the loader
                        m = _DECIMAL_CELL.match(_RATE_TAIL.sub("", cell) if _MN46_RATE_TAIL else cell)
                        if m:                       # mn17: the loader stores the ROUND_HALF_UP integer
                            v = int(Decimal(m.group(1).replace(",", "")).to_integral_value(rounding=ROUND_HALF_UP))
                            if abs(v) >= MIN_AMOUNT:
                                target.append((v, mb.norm(label)[:80], col, blank_row))
                            continue
                    if v is None and _MN77_SAME_MULTI_PRINT and _multi_print(cell):
                        st.multi_prints.add(_multi_print(cell))
                    if v is None and _MN98_STACKED_INPUT_TWIN and not copies and _STACKED_INPUT_CELL.match(cell):
                        first_line = _read_source_cell(re.split(r"&cr;|\n", cell, maxsplit=1)[0].strip())
                        if first_line is not None and abs(first_line) >= MIN_AMOUNT:
                            st.pershare_valueset[first_line] += 1      # mn98: cleared like a mn43 twin
                    if v is None or abs(v) < MIN_AMOUNT or _per_share_label_skipped(ps_label):
                        if v is not None and abs(v) >= MIN_AMOUNT and not copies:
                            st.pershare_valueset[v] += 1      # mn43
                        if not copies and mc.parse_amount(cell) not in (None, mc._EMPTY):
                            st.n_skipped += 1
                        continue
                    target.append((v, mb.norm(label)[:80], col, blank_row))
        if st.prior_valueset and not (st.amounts or st.alt_amounts):
            st.prior_only = True
        if st.amounts or st.alt_amounts or st.prior_valueset:
            st.values = tuple(a[0] for a in st.amounts)
            st.alt_values = tuple(a[0] for a in st.alt_amounts)
            st.valueset = Counter(st.alt_values)           # superset: overlap scoring
            st.labels = frozenset(a[1] for a in st.alt_amounts if a[1])
            out.append(st)
    return out, found


@dataclass
class DbTable:
    basis: str
    seq: int
    amounts: list = field(default_factory=list)    # [(printed_int, label_raw, col_label, row_order, col_index)]
    n_skipped: int = 0
    values: tuple = ()
    valueset: Counter = field(default_factory=Counter)
    labels: frozenset = frozenset()
    skipped: list = field(default_factory=list)    # mn68: [(label levels, {printed amounts}, leading amount)] of the cells left out
    multi_raw: dict = field(default_factory=dict)  # mn77: (row_order, col_index) -> value_raw of a valueless multi-amount cell


def _label_parts(label: str) -> tuple:
    """mn68 - every level of a DB row label ('파생상품부채>전환상환우선주'): the source side may name the row by the outer one."""
    return tuple(p for p in (mb.norm(x)[:80] for x in (label or "").split(">")) if p)


def _skipped_amounts(r) -> set:
    """mn68 - the amounts a left-out DB cell prints. value_raw is the printed text, so its amounts count with either sign. A
    value_won counts only when no unit was applied: a per-share price multiplied by the table unit (26,273원 stored as
    26,273,000) is a wrong value, and its finding must stay."""
    if r.value_won is not None:
        return {int(r.value_won)} if not r.adecimal and r.value_won == int(r.value_won) else set()
    raw = r.value_raw or ""
    if _MN69_LEADING_AMOUNT:
        raw = _SPACED_COMMA.sub("", raw)
    out = {int(m.group(0).replace(",", "")) for m in _RAW_AMOUNT.finditer(raw)}
    v = _read_db_raw(raw) if raw else None
    if v is None:
        v = _read_decimal_won_unit(raw)          # mn75: a cell left without value_won still prints this amount
    if v is not None:
        out.add(abs(v))
    if _MN76_PRINTED_RAW_CELL and raw:
        v76 = _read_source_cell(raw)             # mn76: the same print reads as the same number on both sides
        if v76 is not None and v76 != mc._EMPTY:
            out.add(abs(v76))
        if _MN76_DOT_THOUSANDS.fullmatch(raw.strip()):
            out.add(int(re.sub(r"\D", "", raw)))
    return out | {-v for v in out}


def _printed_with_unit(r) -> set:
    """mn96 - the printed number of a stored value whose table unit was applied (24,969 million stored as 24,969,000,000)."""
    scale = r.adecimal or 0
    if scale >= 0:
        return {int(r.value_won) * 10 ** scale}
    q, rem = divmod(int(r.value_won), 10 ** (-scale))
    return set() if rem else {q}


def _take_skipped(skipped: list, src: int, label: str) -> bool:
    """mn68 - True (and the amount is used up) when a left-out DB cell of the table prints `src`."""
    inner = _inner_label(label)
    for parts, amounts, _ in skipped:
        if src in amounts and (abs(src) >= _MN68_LONE_AMOUNT or any(_label_like(inner, p) for p in parts)):
            amounts -= {src, -src}
            return True
    if _MN69_LEADING_AMOUNT:
        led = [amounts for _, amounts, lead in skipped if lead == abs(src) and src in amounts]
        if len(led) == 1:
            led[0].difference_update({src, -src})
            return True
    return False


def _undisplace_stack_totals(findings: list, skipped: list) -> list:
    """mn111 - drop the pair (missing_cell X, value db=X src=Y) when the row of X is the DB row that holds X and Y is
    printed in a left-out cell of the table: X is stored, and Y is stored as a line of a stacked cell. A real wrong
    value keeps its finding, because Y is then printed in no left-out cell."""
    drop: set[int] = set()
    for i, m in enumerate(findings):
        if m.get("kind") != "missing_cell" or m.get("src") is None:
            continue
        name = _inner_label(m.get("label") or "")
        for j, v in enumerate(findings):
            if j in drop or v.get("kind") != "value" or v.get("db") != m["src"] or v.get("src") == m["src"]:
                continue
            if not name or name not in _label_parts(v.get("label") or ""):
                continue
            if not _take_skipped(skipped, v.get("src"), v.get("src_label") or ""):
                continue
            drop.update((i, j))
            break
    return [f for k, f in enumerate(findings) if k not in drop]


def _leading_amount(r) -> int | None:
    """mn69 - the grouped amount a left-out DB cell starts with, when other text follows it."""
    raw = _SPACED_COMMA.sub("", (r.value_raw or "").strip()) if r.value_won is None else ""
    m = re.match(r"\(?-?(\d{1,3}(?:,\d{3})+)(?![\d,.])(?=.*[^\s\d,.()\-])", raw, re.S)
    return int(m.group(1).replace(",", "")) if m else None


def load_db_tables(conn, rcept: str) -> list[DbTable]:
    from sqlalchemy import text
    return tables_from_rows(conn.execute(text("""
            SELECT basis, table_seq, row_order, label_raw, col_index, col_label, value_won,
                   adecimal, value_raw
            FROM note_lines WHERE rcept_no = :r AND source_doc IS NULL   -- R435: attachment rows are not in the body source
            ORDER BY basis, table_seq, row_order, col_index"""), {"r": rcept}))


_ANGLE_GROUP = re.compile(r"<[^<>]*>")


def _innermost_label(label: str) -> str:
    """mn23: last '>' segment of a DB label; a '>' inside '<...>' ('배당금 <주당 배당금(액면배당률)>:') is part of the text."""
    return _ANGLE_GROUP.sub(lambda m: m.group(0).replace(">", ""), label).split(">")[-1]


def tables_from_rows(rows) -> list[DbTable]:
    """DbTables from note_lines rows (anything with those attributes: DB rows, or freshly
    extracted ReportLineRow objects - `vq.py`/scripts use that to see what a reload would change)."""
    tabs: dict[tuple, DbTable] = {}
    for r in rows:
        t = tabs.setdefault((r.basis, r.table_seq), DbTable(r.basis or "", r.table_seq))
        _inner = _innermost_label(r.label_raw or "")
        # mn56 (2026-12-18, 컴투스 20190814002484 table 147): '기본주당순이익을 계산하기 위한 보통주식수' is a SHARE COUNT row whose label
        # only contains '주당'; the DB side skipped it as per-share while the source side read it, so the stored 12,206,670주 was
        # reported as a missing cell (EPS denominator rows of many companies)
        if _PER_SHARE.search(_inner) and not (_MN56_SHARE_COUNT_LABEL and _is_share_count_label(_inner)):      # mn21: innermost label only
            t.n_skipped += 1
            amounts = _skipped_amounts(r)
            if (_is_dividend_total_row(_inner, r.value_won)                                                  # mn96
                    or _is_narrative_row_total(_inner, r.col_label, r.value_won)):                           # mn114
                amounts |= _printed_with_unit(r)
            t.skipped.append((_label_parts(r.label_raw), amounts, _leading_amount(r)))
            continue
        if r.value_won is None:
            v = _read_db_raw(r.value_raw) if r.value_raw else None
            if v is None or abs(v) < MIN_AMOUNT:
                t.n_skipped += 1
                t.skipped.append((_label_parts(r.label_raw), _skipped_amounts(r), _leading_amount(r)))
                continue
            t.amounts.append((v, r.label_raw or "", r.col_label or "", r.row_order, r.col_index))
            if _multi_print(r.value_raw):
                t.multi_raw[(r.row_order, r.col_index)] = r.value_raw
            if _MN76_PRINTED_RAW_CELL:
                # mn76: the other amounts printed in the same cell are stored too ('281,457\n9,595')
                rest = _skipped_amounts(r) - {v, -v}
                if rest:
                    t.skipped.append((_label_parts(r.label_raw), rest, None))
            continue
        if r.value_won == 0:
            continue
        scale = r.adecimal or 0
        if scale > 0:
            printed = r.value_won * 10 ** scale
        else:
            q, rem = divmod(abs(r.value_won), 10 ** (-scale))
            if rem:                         # the printed number had decimals
                t.n_skipped += 1
                continue
            printed = q if r.value_won > 0 else -q
        if abs(printed) < MIN_AMOUNT or _is_year(int(printed)):
            t.n_skipped += 1
            if abs(printed) >= MIN_AMOUNT:                    # '2,058' looks like a year here, the source side read its comma
                t.skipped.append((_label_parts(r.label_raw), {int(printed)}, None))
            continue
        t.amounts.append((int(printed), r.label_raw or "", r.col_label or "", r.row_order, r.col_index))
    out = []
    for t in tabs.values():
        if t.amounts:
            t.values = tuple(a[0] for a in t.amounts)
            t.valueset = Counter(t.values)
            t.labels = frozenset(mb.norm(a[1].split(">")[-1])[:80] for a in t.amounts if a[1])
            out.append(t)
    return out


def _all_amounts_printed(t: "DbTable", src_union: set, src_tables: list) -> bool:
    """mn102 - True when each amount of an unpaired DB table is printed in the source notes of its basis: either as a
    source amount, or as a stored multi-amount print that equals a current-period source cell (mn77)."""
    if not _MN102_MULTI_PRINT_TABLE or not t.multi_raw:
        return False
    prints = set().union(*(s.multi_prints for s in src_tables if s.basis == t.basis))
    return all(a[0] in src_union or _same_multi_print(t.multi_raw.get((a[3], a[4]), ""), prints) for a in t.amounts)


def _all_amounts_line_paired(t: "DbTable", src_union: set, src_tables: list) -> bool:
    """mn106 - True when each amount of an unpaired DB table is a source amount of its basis, or is printed in the
    source on one line with the same innermost name (`_stacked_line_pairs`), and at least one is of the second kind."""
    if not _MN106_LINE_PAIR_TABLE or not t.amounts:
        return False
    left: Counter = Counter()
    for s in src_tables:
        if s.basis == t.basis:
            left.update(s.line_pairs)
    paired = 0
    for a in t.amounts:
        if a[0] in src_union:
            continue
        key = (a[0], _inner_label(a[1]))
        if left.get(key, 0) <= 0:
            return False
        left[key] -= 1
        paired += 1
    return paired > 0


def _pair_score(t: "DbTable", s: "SrcTable") -> float:
    v = _jaccard(t.valueset, s.valueset)
    if not t.labels or not s.labels:
        return v
    lab = len(t.labels & s.labels) / len(t.labels | s.labels)
    return max(v, (v + lab) / 2)


def _jaccard(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    inter = sum((a & b).values())
    union = sum((a | b).values())
    return inter / union if union else 0.0


def _align(db: DbTable, src_values: tuple, src_amounts: list) -> list[dict]:
    out: list[dict] = []
    src = SimpleNamespace(values=src_values, amounts=src_amounts)
    sm = difflib.SequenceMatcher(None, db.values, src.values, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        n = min(i2 - i1, j2 - j1) if op == "replace" else 0
        for k in range(n):
            d, s = db.amounts[i1 + k], src.amounts[j1 + k]
            out.append({"kind": "value", "db": d[0], "src": s[0], "label": d[1][:120],
                        "col_label": d[2][:80], "src_label": s[1], "row_order": d[3],
                        "col_index": d[4]})
        for k in range(i1 + n, i2):
            d = db.amounts[k]
            out.append({"kind": "extra_cell", "db": d[0], "label": d[1][:120],
                        "col_label": d[2][:80], "row_order": d[3], "col_index": d[4]})
        for k in range(j1 + n, j2):
            s = src.amounts[k]
            if _MN31_BLANK_LABEL_LIMIT and len(s) > 3 and s[3]:
                continue                    # mn31 / R375: the loader drops a blank-first-cell row (a limit)
            out.append({"kind": "missing_cell", "src": s[0], "label": s[1], "src_col": s[2],
                        "prev_db_row": db.amounts[max(0, min(i2, len(db.amounts)) - 1)][3]
                        if db.amounts else None})
    return out


def _fully_stored_sources(db_tables: list, src_tables: list) -> set:
    """mn108 - idx of the source tables whose amounts a DB table of the same basis holds value for value, in order.
    A source print repeated N times needs N such DB tables: otherwise one of the prints may be the partly loaded one."""
    held = Counter((t.basis, t.values) for t in db_tables)
    out = set()
    for s in src_tables:
        for attr in ("values", "alt_values"):
            vals = getattr(s, attr)
            if len(vals) < _MN108_MIN_AMOUNTS:
                continue
            prints = sum(1 for x in src_tables if x.basis == s.basis and getattr(x, attr) == vals)
            if held[(s.basis, vals)] >= prints:
                out.add(s.idx)
    return out


def compare(db_tables: list[DbTable], src_tables: list[SrcTable],
            section_found: bool, max_findings: int | None = MAX_FINDINGS) -> Result:
    res = Result()
    prior_tables = [s for s in src_tables if s.prior_valueset]      # mn38
    src_tables = [s for s in src_tables if not s.prior_only]
    by_basis: dict[str, list[SrcTable]] = defaultdict(list)
    exact: dict[tuple, list[SrcTable]] = defaultdict(list)
    for s in src_tables:
        by_basis[s.basis].append(s)
        exact[(s.basis, s.values)].append(s)
        if s.alt_values != s.values:
            exact[(s.basis, s.alt_values)].append(s)
    src_union = {v for s in src_tables for v in s.alt_values}
    pershare_left = {s.idx: Counter(s.pershare_valueset) for s in src_tables}      # mn43
    # mn31 (b): (basis, amount, innermost label) of every DB cell
    # -> the set of table seqs holding it (the table under comparison does not count: a duplicate value of a
    # row printed in two columns of ITS OWN table may well be the missing one)
    db_cells: dict = defaultdict(set)
    db_amount_labels: dict = defaultdict(list)          # mn34 (c): (basis, amount) -> [(table seq, inner label)]
    for t in db_tables:
        for a in t.amounts:
            if a[1]:
                inner = mb.norm(a[1].split(">")[-1])[:80]
                db_cells[(t.basis, a[0], inner)].add(t.seq)
                db_amount_labels[(t.basis, a[0])].append((t.seq, inner))
    db_union = {v for t in db_tables for v in t.values}
    stored = _fully_stored_sources(db_tables, src_tables) if _MN108_SOURCE_STORED_ELSEWHERE else set()
    used: set[int] = set()
    counts = {"db_tables": len(db_tables), "exact": 0, "differs": 0, "extra_table": 0}
    for t in db_tables:
        cands = [s for s in exact.get((t.basis, t.values), []) if s.idx not in used] \
            or exact.get((t.basis, t.values), [])
        if cands:
            used.add(cands[0].idx)
            counts["exact"] += 1
            continue
        pool = by_basis.get(t.basis) or src_tables
        if _MN38_PRIOR_SIBLING and t.values and any(
                _jaccard(t.valueset, s.prior_valueset) >= 0.9 for s in prior_tables if s.basis == t.basis):
            counts["prior_sibling_tables"] = counts.get("prior_sibling_tables", 0) + 1
            continue
        scored = sorted(((_pair_score(t, s), s) for s in pool), key=lambda x: -x[0])
        if not scored or scored[0][0] < MATCH_MIN:
            # mn19: a table the pairing score cannot match (one or two amounts, a source table split
            # or merged differently) is no extra table when every amount it holds is printed
            # somewhere in the source notes of its basis
            if t.values and all(v in src_union for v in t.values):
                counts["by_values"] = counts.get("by_values", 0) + 1
                continue
            if t.values and _all_amounts_printed(t, src_union, src_tables):
                counts["by_multi_print"] = counts.get("by_multi_print", 0) + 1
                continue
            if _all_amounts_line_paired(t, src_union, src_tables):
                counts["by_line_pair"] = counts.get("by_line_pair", 0) + 1
                continue
            counts["extra_table"] += 1
            res.findings.append({"kind": "extra_table", "basis": t.basis, "table_seq": t.seq,
                                 "match": round(scored[0][0], 2) if scored else 0.0,
                                 "head": [a[1][:40] for a in t.amounts[:2]]})
            continue
        top = [x for x in scored[:6] if x[0] >= scored[0][0] - 0.05]
        best = max(top, key=lambda x: (x[0], difflib.SequenceMatcher(
            None, t.values, x[1].alt_values, autojunk=False).ratio() if len(t.values) < 600 else 0))[1]
        used.add(best.idx)
        counts["differs"] += 1
        a = _align(t, best.values, best.amounts)
        b = _align(t, best.alt_values, best.alt_amounts) if best.alt_values != best.values else a
        label_text = "\n".join(f"{x[1]}\n{x[2]}" for x in t.amounts)
        skipped = [(lab, set(v), lead) for lab, v, lead in t.skipped if v] if _MN68_SKIPPED_CELL_PRINTS_IT else []
        line_left = Counter(best.line_pairs)                 # mn104
        twins: Counter = Counter()
        first_of_table = len(res.findings)
        chosen = a if len(a) <= len(b) else b
        if _MN111_STACK_TOTAL_ORDER:
            n_before = len(chosen)
            chosen = _undisplace_stack_totals(chosen, skipped)
            if len(chosen) != n_before:
                counts["stack_total_order"] = counts.get("stack_total_order", 0) + (n_before - len(chosen)) // 2
        for f in chosen:
            if f.get("kind") == "extra_cell":
                key = (f.get("db"), _inner_label(f.get("label") or ""))
                if line_left.get(key, 0) > 0:
                    line_left[key] -= 1
                    twins[f["db"]] += 1
                    counts["stacked_line_twin"] = counts.get("stacked_line_twin", 0) + 1
                    continue
            # mn108: the paired source table is stored in full by another DB table, so its cells are not missing
            if f.get("kind") == "missing_cell" and best.idx in stored:
                counts["source_stored_elsewhere"] = counts.get("source_stored_elsewhere", 0) + 1
                continue
            # mn20: a 'value' difference whose two numbers both exist on the other side of the
            # filing (the DB amount in some source table, the source amount in some DB table) is a
            # row aligned to the wrong line (comparison tables of two years, duplicated blocks),
            # not a wrong amount; a sign flip or a scaled amount has no such twin
            if f.get("kind") == "value" and f.get("db") in src_union and f.get("src") in db_union:
                counts["value_elsewhere"] = counts.get("value_elsewhere", 0) + 1
                continue
            # mn25: an amount cell the loader took for the row label ('15,400,000>2019.01.01~ ...' a share
            # count in front of a period; a first all-amount row read as header text) is stored in the
            # label as printed, not missing
            if _MN25_AMOUNT_IN_LABEL and f.get("kind") == "missing_cell" and f.get("src") is not None \
                    and re.search(rf"(?<![\d,]){abs(f['src']):,}(?![\d,])", label_text):
                counts["amount_in_label"] = counts.get("amount_in_label", 0) + 1
                continue
            if f.get("kind") == "missing_cell" and f.get("src") is not None \
                    and _take_skipped(skipped, f["src"], f.get("label") or ""):
                counts["in_skipped_cell"] = counts.get("in_skipped_cell", 0) + 1
                continue
            # mn31 (b): the amount and its row label are both printed in another table of this basis
            # mn31 (b) with mn34 (b): the innermost label on both sides, normalised the same way
            if _MN31_LABEL_VALUE_ELSEWHERE and f.get("kind") == "missing_cell" and f.get("src") is not None \
                    and f.get("label") and not _GENERIC_TOTAL.match(_inner_label(f["label"])) \
                    and (db_cells.get((t.basis, f["src"], _inner_label(f["label"])), set()) - {t.seq}):
                counts["label_value_elsewhere"] = counts.get("label_value_elsewhere", 0) + 1
                continue
            # mn34 (c): the same amount in another DB table of this basis under a similar label
            if _MN34_LABEL_LIKE_ELSEWHERE and f.get("kind") == "missing_cell" and f.get("src") is not None \
                    and f.get("label") and any(
                        seq != t.seq and _label_like(_inner_label(f["label"]), lab)
                        for seq, lab in db_amount_labels.get((t.basis, f["src"]), [])):
                counts["label_like_elsewhere"] = counts.get("label_like_elsewhere", 0) + 1
                continue
            # mn43: the DB labels the row by its first cell, the source side judged per-share by the LAST text cell
            # ('전환권에 관한 사항: | 1주당 전환가격(주1) | 3,726원'): an extra DB cell equal to such a skipped amount is that cell
            if _MN43_PERSHARE_TWIN and f.get("kind") == "extra_cell" and pershare_left.get(best.idx, Counter()).get(f.get("db"), 0) > 0:
                pershare_left[best.idx][f["db"]] -= 1
                counts["pershare_twin"] = counts.get("pershare_twin", 0) + 1
                continue
            if _MN77_SAME_MULTI_PRINT and f.get("kind") == "extra_cell" \
                    and _same_multi_print(t.multi_raw.get((f.get("row_order"), f.get("col_index")), ""), best.multi_prints):
                counts["same_multi_print"] = counts.get("same_multi_print", 0) + 1
                continue
            res.findings.append({**f, "basis": t.basis, "table_seq": t.seq, "src_table": best.idx})
        if twins:
            # mn104: the source side read the first line of the stack as the row's own amount; its stored twin was
            # just cleared, so it is no missing cell either
            kept = []
            for f in res.findings[first_of_table:]:
                if f["kind"] == "missing_cell" and twins.get(f.get("src"), 0) > 0:
                    twins[f["src"]] -= 1
                    continue
                kept.append(f)
            res.findings[first_of_table:] = kept
    counts["source_numeric_tables"] = len(src_tables)
    counts["unmatched_source_tables"] = sum(1 for s in src_tables if s.idx not in used)
    counts["skipped_db_cells"] = sum(t.n_skipped for t in db_tables)
    res.counts = counts
    if not section_found and not db_tables:
        res.verdict = "no_structure"
    elif res.findings:
        res.verdict = "mismatch"
    else:
        res.verdict = "clean"
    if max_findings is not None and len(res.findings) > max_findings:
        counts["findings_total"] = len(res.findings)
        res.findings = res.findings[:max_findings]
    return res


def compare_filing(conn, rcept: str, xml_path: str,
                   max_findings: int | None = MAX_FINDINGS) -> Result:
    src, found = load_source_tables(xml_path)
    return compare(load_db_tables(conn, rcept), src, found, max_findings)
