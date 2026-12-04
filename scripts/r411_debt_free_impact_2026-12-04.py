"""R411 impact on the debt-free test (fin2/layer3/combine.py::_R343_NOTE_SQL), read only.

The test counts, per filing, note rows that name borrowings/bonds with a non-zero value (any column,
any basis). R411 removes prior-period columns and policy notes, so a filing whose ONLY such rows were
prior-period (or policy) cells goes from n_debt > 0 to n_debt = 0 - the one case where the test's
answer can change (not debt-free -> maybe debt-free). This script lists those filings.

Usage: .venv/bin/python scripts/r411_debt_free_impact_2026-12-04.py
"""
import time
from collections import defaultdict

from sqlalchemy import text

from collector.db import get_session
from fin2.extract.note_scope import is_accounting_policy_title, is_prior_period_label
from fin2.layer3.combine import _R343B_NOTE_NOT_DEBT_PAT

SQL = text(r"""
    SELECT n.rcept_no, n.basis, n.table_seq, n.col_label, rt.section_path
    FROM note_lines n
    LEFT JOIN report_tables rt ON rt.rcept_no = n.rcept_no AND rt.statement = 'note'
         AND rt.basis IS NOT DISTINCT FROM n.basis AND rt.table_seq = n.table_seq
    WHERE coalesce(n.value_won, 0) <> 0 AND n.label_raw !~ :not_debt AND (
            (n.label_raw ~ '차\s*입' AND n.label_raw !~ '(대\s*여|이\s*자|한\s*도|약\s*정|원\s*료|유\s*가\s*증\s*권)')
         OR (n.label_raw ~ '사\s*채' AND n.label_raw !~ '(이\s*자|제\s*외|발\s*행\s*비|상\s*환\s*손\s*익|사\s*채\s*권)')
         OR n.label_raw ~* 'borrow')
""")

t0 = time.time()
before, after = defaultdict(int), defaultdict(int)
with get_session() as s:
    conn = s.connection().execution_options(stream_results=True)
    for r in conn.execute(SQL, {"not_debt": _R343B_NOTE_NOT_DEBT_PAT}):
        before[r.rcept_no] += 1
        if not (is_prior_period_label(r.col_label) or is_accounting_policy_title(r.section_path)):
            after[r.rcept_no] += 1
flipped = sorted(r for r in before if after.get(r, 0) == 0)
print(f"{time.time() - t0:.0f}s filings with debt rows: {len(before):,}; rows {sum(before.values()):,} -> {sum(after.values()):,}")
print(f"filings whose debt rows all vanish (n_debt > 0 -> 0): {len(flipped):,}")
open("/private/tmp/claude-501/s/644134394326/scratchpad/debt_flipped.txt", "w").write("\n".join(flipped))
print("sample:", flipped[:10])
