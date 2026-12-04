"""R411 - what of the notes is loaded: current-period cells only, and no accounting-policy notes.

Layer 2 (reading scope). Nothing here changes a printed value, a label or a unit (R0-2): a cell is
either stored exactly as read or not stored at all.

Two exclusions (user decision 2026-12-04, plan docs/plans/note_current_period_only_2026-12-04.md):

1. Prior-period cells. The financial statements already load the current period only
   (`store_report_lines`: col_index == 0). A note column whose header names the prior period
   ('전기', '전기말', '전분기', '전반기' ...) is not stored. The header is read with the same
   function layer 3 uses (`note_periods.period_rank_from_label`, word-boundary safe: '전기요금' is not
   the prior period). A column with no period word in its header is kept, so is a table that holds
   a prior period in a table of its own (sibling tables) - telling those apart needs the table-level
   period judge (plan step "(다)"), which is not built yet.
2. Notes titled as accounting policy ('중요한 회계정책', '회계정책의 변경', '재무제표 작성기준 및
   중요한 회계정책', '유의적인 회계정책', '중요한 회계처리방침'). '일반사항', '회계추정' and
   notes that merely mention a policy are kept.

A note table without any title ('제목 없는 주석 본문') is kept (undecided, user will look at it).
"""
from __future__ import annotations

import re

from parser.common.note_periods import period_rank_from_label

# Switch for the A/B measurement and for tests; the loader never turns it off.
_R411_NOTE_SCOPE = True
_R411_PRIOR_COLUMNS = True
_R411_POLICY_NOTES = True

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


def is_prior_period_label(col_label: str | None) -> bool:
    return period_rank_from_label(col_label) == 1


def note_line_excluded(line) -> bool:
    """True when a note row (ReportLineRow-like: statement, col_label, section_path) is not loaded."""
    if not _R411_NOTE_SCOPE or getattr(line, "statement", None) != "note":
        return False
    if _R411_PRIOR_COLUMNS and is_prior_period_label(getattr(line, "col_label", None)):
        return True
    if _R411_POLICY_NOTES and is_accounting_policy_title(getattr(line, "section_path", None)):
        return True
    return False


def filter_note_lines(lines):
    """`lines` without the excluded note rows. Body rows are never touched."""
    return [l for l in lines if not note_line_excluded(l)]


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
    for l in lines:
        if l.statement != "note":
            kept.append(l)
            continue
        if _R411_POLICY_NOTES and is_accounting_policy_title(l.section_path):
            policy_tables.add((l.basis, l.table_seq))
            drop += 1
            continue
        if _R411_PRIOR_COLUMNS and is_prior_period_label(l.col_label):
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
