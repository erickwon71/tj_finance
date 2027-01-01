"""Verification campaign operations — everything `scripts/vq.py` does, as plain functions.

State lives only in the `verification` schema (fin2/verification/schema.sql). Nothing here
keeps state in memory between commands, so any session in either worktree can resume.

Roles (decided by the DB login, see schema.sql::actor_role):
  verify (camp_run)        claim/show/pass/skip/issue add/done, recheck/close/reopen
  fix    (camp_err_review) fix-queue, batch new/reload/mark-fixed, ask
  admin  (main checkout)   init/import/sync, anything
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

from collector.db import engine
from fin2.verification.session_info import REPO_ROOT, parser_commit, worktree_name

DART_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}"
LEASE_MINUTES = 120
MAX_RETRIES = 3
ALL_SCOPES = tuple(f"{p}-{s}" for p in ("sep", "con") for s in ("bs", "is", "cf", "sce"))
_PERIOD_ORDER = "CASE p.fiscal_period WHEN 'FY' THEN 4 WHEN 'Q3' THEN 3 WHEN 'H1' THEN 2 ELSE 1 END"

# Eras in global priority order: every company's 2015+ comes before any 2014 slot, and so on back
# in time (same rule as scripts/layer2_review.py _ERA_RANK_SQL). 2014 and earlier join the
# verification scope ONE fiscal year at a time (TODO A-5, user decision 2026-11-21): load the year
# first (scripts/reload_fiscal_year_full.py + the layer-3 rebuild), then `vq.py init` that era.
ERAS = {"2015+": (1, 2015, 9999), "2014": (2, 2014, 2014), "2013": (3, 2013, 2013),
        "2012": (4, 2012, 2012), "2011": (5, 2011, 2011),
        "2007-10": (6, 2007, 2010), "pre-2007": (7, 1999, 2006)}


# ─── fix → verify hand-off of a "no code fix needed" conclusion (2026-10-03) ───
# fix releases a parked issue with `batch mark-fixed --exclude ... --verdict no_fix|defer`.
#   no_fix — the fix side concluded: source defect / false report, the DB is right. The
#            verify runner withdraws it on its own (`withdraw_released`, no model run), and
#            add_issues() refuses to register the same cell again while its DB value is
#            unchanged. Before this, the conclusion only lived in free-text evidence: verify
#            never acted on it, the issue sat `open` in fix_queue and the reviewer registered
#            the same cell again — both sides re-investigated it and spent quota.
#   defer  — the DB is wrong or the call is postponed: stays `open` but is held out of
#            fix_queue / batch_new (_HELD_SQL); `issues --held` lists it.
RELEASE_EVIDENCE_LIKE = "fix_batch:%released (not fixed):%"
NO_FIX_TAG, DEFER_TAG = "[no_fix]", "[defer]"
RELEASE_VERDICTS = ("no_fix", "defer")
WITHDRAWN_NO_FIX_PREFIX = "[withdrawn][no_fix]"
# A closing event (alias `e`) that records a "no code fix needed" verdict. The `[admin] batch
# #N 결론 ... 코드수정 불필요` form is the hand-written withdraw of batches #22 and #59.
_NO_FIX_CLOSE_SQL = (f"(e.evidence LIKE '{WITHDRAWN_NO_FIX_PREFIX}%' OR "
                     "(e.evidence LIKE '[admin] batch #%' AND e.evidence LIKE '%코드수정 불필요%'))")


def _released_sql(tag_cond: str) -> str:
    """Issue `i` whose latest transition is a fix-side release matching `tag_cond` (on `t`)."""
    return f"""EXISTS (SELECT 1 FROM (SELECT e.evidence FROM verification.issue_events e
                       WHERE e.issue_id = i.issue_id AND e.action = 'transition'
                       ORDER BY e.at DESC, e.event_id DESC LIMIT 1) t
                WHERE t.evidence LIKE '{RELEASE_EVIDENCE_LIKE}' AND {tag_cond})"""


# Released with --verdict no_fix and not yet withdrawn by verify: out of the fix queue.
_PENDING_WITHDRAW_SQL = _released_sql(f"t.evidence LIKE '%: {NO_FIX_TAG}%'")
# Held back from new batches (2026-10-09): released with --verdict defer (alignment rules,
# other cause, user decision pending), or frozen by user decision — residual R162-e sign_flip
# registered before 2026-09-26 (PARSING_RULES R0-1 0항). Without this every `batch new` swept
# them up again and each had to be excluded again. `vq.py issues --type X --held` lists them.
_HELD_SQL = ("(" + _released_sql(f"t.evidence LIKE '%: {DEFER_TAG}%'")
             + " OR (i.error_type = 'sign_flip' AND i.rule_id = 'R162-e'"
               " AND i.created_at < TIMESTAMPTZ '2026-09-26 00:00:00+09'))")
# Released before --verdict existed (untagged). Those were mixed (checked 2026-10-03: of 37,
# 30 no-fix conclusions and 7 deferred), so they are only taken by explicit id
# (`withdraw-released --ids`), never wholesale.
_UNTAGGED_RELEASE_SQL = _released_sql(
    f"t.evidence NOT LIKE '%: {NO_FIX_TAG}%' AND t.evidence NOT LIKE '%: {DEFER_TAG}%'")


class VqError(RuntimeError):
    """A refused operation. The message is meant for the operator (Korean)."""


@dataclass(frozen=True)
class Slot:
    corp_code: str
    fiscal_year: int
    fiscal_period: str

    @classmethod
    def parse(cls, s: str) -> "Slot":
        try:
            corp, fy, fp = s.split(":")
            return cls(corp, int(fy), fp.upper())
        except ValueError as exc:
            raise VqError(f"슬롯 형식은 CORP:YEAR:PERIOD (예 00126380:2024:FY) — 받은 값 {s!r}") from exc

    def __str__(self) -> str:
        return f"{self.corp_code}:{self.fiscal_year}:{self.fiscal_period}"

    def params(self) -> dict:
        return {"c": self.corp_code, "y": self.fiscal_year, "p": self.fiscal_period}


def _begin(evidence: str | None = None, reason: str | None = None):
    """Transaction with optional per-transaction GUCs read by the triggers."""
    conn = engine.connect()
    trans = conn.begin()
    if evidence:
        conn.execute(text("SELECT set_config('verification.evidence', :e, true)"),
                     {"e": evidence[:2000]})
    if reason:
        conn.execute(text("SELECT set_config('verification.load_reason', :r, true)"),
                     {"r": reason[:120]})
    return conn, trans


class _Tx:
    def __init__(self, evidence: str | None = None, reason: str | None = None):
        self.evidence, self.reason = evidence, reason

    def __enter__(self):
        self.conn, self.trans = _begin(self.evidence, self.reason)
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.trans.commit()
            else:
                self.trans.rollback()
        finally:
            self.conn.close()
        return False


def role() -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT verification.actor_role()")).scalar_one()


def whoami() -> dict:
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT session_user::text AS db_user, verification.actor_role() AS role, "
            "verification.actor() AS actor, current_setting('verification.parser_commit', true) "
            "AS parser_commit")).mappings().one()
    return {**row, "worktree": worktree_name(), "repo": str(REPO_ROOT)}


def _require(*allowed: str) -> str:
    r = role()
    if r not in allowed and r != "admin":
        raise VqError(f"이 명령은 {'/'.join(allowed)} 역할 전용이다(현재 {r}). "
                      f"워크트리 .env 의 DATABASE_URL 을 확인할 것.")
    return r


# ═══════════════════════════════ init / sync ═══════════════════════════════
# Same universe as scripts/layer2_review.py (_UNIVERSE_SQL): active listed common stock,
# foreign issuers (stock_code 9xxxxx, R7) excluded, ranked by latest market cap.
_UNIVERSE_SQL = """
    WITH last_close AS (
        SELECT DISTINCT ON (stock_code) stock_code, close_price
        FROM stock_prices WHERE close_price IS NOT NULL
        ORDER BY stock_code, trade_date DESC
    ), last_shares AS (
        SELECT DISTINCT ON (corp_code) corp_code, shares_out
        FROM report_shares_outstanding
        ORDER BY corp_code, as_of_date DESC NULLS LAST, rcept_no DESC
    )
    SELECT c.corp_code,
           row_number() OVER (ORDER BY lc.close_price::bigint * ls.shares_out DESC NULLS LAST,
                              c.corp_code) AS corp_rank
    FROM corporations c
    LEFT JOIN last_close lc ON lc.stock_code = c.stock_code
    LEFT JOIN last_shares ls ON ls.corp_code = c.corp_code
    WHERE c.is_active AND c.stock_code IS NOT NULL AND c.stock_code NOT LIKE '9' || '%'
      AND c.coverage_class = 'periodic'
"""


def init_era(era: str = "2015+") -> dict:
    """Create/refresh slots and their filings for one era. Idempotent: verdicts are kept,
    only corp_rank is refreshed; new filings join as pending (and demote a passed slot)."""
    _require("admin")
    if era not in ERAS:
        raise VqError(f"알 수 없는 era {era!r} — {', '.join(ERAS)}")
    era_rank, fy_min, fy_max = ERAS[era]
    with _Tx(evidence=f"init {era}") as conn:
        conn.execute(text(f"CREATE TEMP TABLE _u ON COMMIT DROP AS {_UNIVERSE_SQL}"))
        conn.execute(text("""
            CREATE TEMP TABLE _f ON COMMIT DROP AS
            SELECT f.rcept_no, f.corp_code, f.fiscal_year, f.fiscal_period,
                   coalesce(f.is_amendment, false) AS is_amendment,
                   row_number() OVER (PARTITION BY f.corp_code, f.fiscal_year, f.fiscal_period
                                      ORDER BY f.filed_at NULLS LAST, f.rcept_no) AS seq
            FROM filings f JOIN _u USING (corp_code)
            WHERE f.report_type IN ('annual', 'half', 'quarter')
              AND f.fiscal_period IN ('Q1', 'H1', 'Q3', 'FY')
              AND f.fiscal_year BETWEEN :lo AND :hi
              AND f.fiscal_year <= extract(year FROM now())::int
              AND (f.report_nm IS NULL OR position('제출기한연장신고서' IN f.report_nm) = 0)
        """), {"lo": fy_min, "hi": fy_max})
        n_slots = conn.execute(text("""
            INSERT INTO verification.progress
                (corp_code, fiscal_year, fiscal_period, era, era_rank, corp_rank)
            SELECT DISTINCT f.corp_code, f.fiscal_year, f.fiscal_period, :era, :er, u.corp_rank
            FROM _f f JOIN _u u USING (corp_code)
            ON CONFLICT (corp_code, fiscal_year, fiscal_period)
            DO UPDATE SET corp_rank = EXCLUDED.corp_rank
        """), {"era": era, "er": era_rank}).rowcount
        # Inactive (delisted) corps are out of the verification scope (user decision 2026-12-05):
        # their slots stay blocked, never pending. The universe above already skips them for new
        # slots; this catches a slot that was pending when its company became inactive.
        conn.execute(text("""
            UPDATE verification.progress p
               SET status = 'blocked',
                   note = 'inactive corp: out of verification scope (2026-12-05)'
              FROM corporations c
             WHERE c.corp_code = p.corp_code AND c.is_active = false
               AND p.status = 'pending'"""))
        conn.execute(text("""
            CREATE TEMP TABLE _new ON COMMIT DROP AS
            SELECT rcept_no, corp_code, fiscal_year, fiscal_period, seq, is_amendment FROM _f
            WHERE NOT EXISTS (SELECT 1 FROM verification.progress_filings pf
                               WHERE pf.rcept_no = _f.rcept_no)"""))
        n_new = conn.execute(text("""
            INSERT INTO verification.progress_filings
                (rcept_no, corp_code, fiscal_year, fiscal_period, seq_in_slot, is_amendment)
            SELECT rcept_no, corp_code, fiscal_year, fiscal_period, seq, is_amendment FROM _new
            ON CONFLICT (rcept_no) DO NOTHING""")).rowcount
        # Only a passed slot changes state when a filing joins it (it must be re-verified);
        # refreshing every fresh slot on the first init would be pure cost.
        conn.execute(text("""
            SELECT verification.refresh_slot(p.corp_code, p.fiscal_year, p.fiscal_period)
            FROM verification.progress p
            WHERE p.status = 'passed' AND EXISTS (
                SELECT 1 FROM _new n WHERE n.corp_code = p.corp_code
                   AND n.fiscal_year = p.fiscal_year AND n.fiscal_period = p.fiscal_period)"""))
        conn.execute(text("""
            INSERT INTO verification.kv (key, value, updated_at)
            VALUES ('last_sync', now()::text, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"""))
    return {"era": era, "slots_upserted": n_slots, "new_filings": n_new}


SCOPES = ("note", "biz")


def init_scope_era(scope: str, era: str = "2015+") -> dict:
    """Create/refresh the slots and filings of a table scope ('note' = note_lines, 'biz' =
    biz_section_tables). Same universe, ranking and slot key as init_era, kept in the scope's own
    tables (scope_progress / scope_progress_filings) so the report_lines queue is untouched.
    Every filing of the era joins, with or without stored rows: a filing whose source has the
    section but no stored table is exactly what the machine must report."""
    _require("admin")
    if scope not in SCOPES:
        raise VqError(f"알 수 없는 scope {scope!r} — {', '.join(SCOPES)}")
    if era not in ERAS:
        raise VqError(f"알 수 없는 era {era!r} — {', '.join(ERAS)}")
    era_rank, fy_min, fy_max = ERAS[era]
    with _Tx(evidence=f"init {scope} {era}") as conn:
        conn.execute(text(f"CREATE TEMP TABLE _u ON COMMIT DROP AS {_UNIVERSE_SQL}"))
        conn.execute(text("""
            CREATE TEMP TABLE _f ON COMMIT DROP AS
            SELECT f.rcept_no, f.corp_code, f.fiscal_year, f.fiscal_period,
                   coalesce(f.is_amendment, false) AS is_amendment,
                   row_number() OVER (PARTITION BY f.corp_code, f.fiscal_year, f.fiscal_period
                                      ORDER BY f.filed_at NULLS LAST, f.rcept_no) AS seq
            FROM filings f JOIN _u USING (corp_code)
            WHERE f.report_type IN ('annual', 'half', 'quarter')
              AND f.fiscal_period IN ('Q1', 'H1', 'Q3', 'FY')
              AND f.fiscal_year BETWEEN :lo AND :hi
              AND f.fiscal_year <= extract(year FROM now())::int
              AND (f.report_nm IS NULL OR position('제출기한연장신고서' IN f.report_nm) = 0)
        """), {"lo": fy_min, "hi": fy_max})
        n_slots = conn.execute(text("""
            INSERT INTO verification.scope_progress
                (scope, corp_code, fiscal_year, fiscal_period, era, era_rank, corp_rank)
            SELECT DISTINCT :sc, f.corp_code, f.fiscal_year, f.fiscal_period, :era, :er, u.corp_rank
            FROM _f f JOIN _u u USING (corp_code)
            ON CONFLICT (scope, corp_code, fiscal_year, fiscal_period)
            DO UPDATE SET corp_rank = EXCLUDED.corp_rank
        """), {"sc": scope, "era": era, "er": era_rank}).rowcount
        conn.execute(text("""
            CREATE TEMP TABLE _new ON COMMIT DROP AS
            SELECT rcept_no, corp_code, fiscal_year, fiscal_period, seq, is_amendment FROM _f
            WHERE NOT EXISTS (SELECT 1 FROM verification.scope_progress_filings pf
                               WHERE pf.scope = :sc AND pf.rcept_no = _f.rcept_no)"""),
                     {"sc": scope})
        n_new = conn.execute(text("""
            INSERT INTO verification.scope_progress_filings
                (scope, rcept_no, corp_code, fiscal_year, fiscal_period, seq_in_slot, is_amendment)
            SELECT :sc, rcept_no, corp_code, fiscal_year, fiscal_period, seq, is_amendment FROM _new
            ON CONFLICT (scope, rcept_no) DO NOTHING"""), {"sc": scope}).rowcount
        # A passed slot that gained a filing must be re-verified.
        conn.execute(text("""
            SELECT verification.refresh_scope_slot(p.scope, p.corp_code, p.fiscal_year, p.fiscal_period)
            FROM verification.scope_progress p
            WHERE p.scope = :sc AND p.status = 'passed' AND EXISTS (
                SELECT 1 FROM _new n WHERE n.corp_code = p.corp_code
                   AND n.fiscal_year = p.fiscal_year AND n.fiscal_period = p.fiscal_period)"""),
                     {"sc": scope})
    return {"scope": scope, "era": era, "slots_upserted": n_slots, "new_filings": n_new}


def sync_if_stale(hours: int = 6) -> dict | None:
    """Pick up new filings/slots at most every few hours (called by the runner's claim)."""
    with engine.connect() as conn:
        last = conn.execute(text(
            "SELECT updated_at FROM verification.kv WHERE key = 'last_sync'")).scalar()
        stale = last is None or conn.execute(text(
            "SELECT :t < now() - make_interval(hours => :h)"),
            {"t": last, "h": hours}).scalar()
    if not stale or role() != "admin":
        return None
    return init_era("2015+")


# ═══════════════════════════════ import legacy queue ═══════════════════════════════
def import_legacy_queue(dry_run: bool = True) -> dict:
    """layer2_review_queue verdicts → progress_filings (2015+ only).

    pass → passed (scopes/note/time kept; baseline = current content, see design §6),
    skipped → skipped. fail/blocked/reloaded stay pending: they get re-verified, and the
    camp_run markdown issues are imported separately.
    """
    _require("admin")
    with _Tx(evidence="import layer2_review_queue") as conn:
        counts = dict(conn.execute(text("""
            SELECT q.status, count(*) FROM layer2_review_queue q
            JOIN verification.progress_filings pf USING (rcept_no)
            GROUP BY q.status""")).fetchall())
        missing = conn.execute(text("""
            SELECT q.status, count(*) FROM layer2_review_queue q
            WHERE q.fiscal_year >= 2015 AND q.status IN ('pass', 'skipped')
              AND NOT EXISTS (SELECT 1 FROM verification.progress_filings pf
                               WHERE pf.rcept_no = q.rcept_no)
            GROUP BY q.status""")).fetchall()
        out = {"queue_status_in_scope": counts, "not_in_universe": dict(missing)}
        if dry_run:
            return out
        passed = conn.execute(text("""
            SELECT q.rcept_no, q.verified_scopes, q.note, q.reviewed_at, q.owner
            FROM layer2_review_queue q JOIN verification.progress_filings pf USING (rcept_no)
            WHERE q.status = 'pass' AND pf.status = 'pending'""")).mappings().all()
        for r in passed:
            conn.execute(text("SELECT verification.ensure_baseline(:r)"), {"r": r["rcept_no"]})
            scopes = [s.strip() for s in (r["verified_scopes"] or "").split(",") if s.strip()]
            conn.execute(text("""
                UPDATE verification.progress_filings pf
                   SET status = 'passed', verified_load_seq = fl.load_seq,
                       verified_scopes = CAST(:sc AS text[]),
                       verified_scope_hashes = fl.scope_hashes,
                       verified_at = coalesce(:at, now()), verified_by = :by,
                       note = left('[legacy layer2_review pass] ' || coalesce(:note, ''), 2000),
                       updated_at = now()
                  FROM verification.filing_loads fl
                 WHERE pf.rcept_no = :r AND fl.rcept_no = pf.rcept_no"""),
                {"r": r["rcept_no"], "sc": scopes or None, "at": r["reviewed_at"],
                 "by": r["owner"] or "legacy", "note": r["note"]})
        skipped = conn.execute(text("""
            UPDATE verification.progress_filings pf
               SET status = 'skipped', verified_at = coalesce(q.reviewed_at, now()),
                   verified_by = coalesce(q.owner, 'legacy'),
                   note = left('[legacy layer2_review skip] ' || coalesce(q.note, ''), 2000),
                   updated_at = now()
              FROM layer2_review_queue q
             WHERE q.rcept_no = pf.rcept_no AND q.status = 'skipped'
               AND pf.status = 'pending'""")).rowcount
        slots = conn.execute(text("""
            SELECT DISTINCT pf.corp_code, pf.fiscal_year, pf.fiscal_period
            FROM verification.progress_filings pf JOIN layer2_review_queue q USING (rcept_no)
            WHERE q.status IN ('pass', 'skipped')""")).fetchall()
        for c, y, p in slots:
            conn.execute(text("SELECT verification.refresh_slot(:c, :y, :p)"),
                         {"c": c, "y": y, "p": p})
        out.update({"imported_pass": len(passed), "imported_skipped": skipped,
                    "slots_refreshed": len(slots)})
    return out


# ═══════════════════════════════ claim / show ═══════════════════════════════
def _reap_expired(conn) -> int:
    """Expired leases (crashed session) go back to the queue with retry_count + 1."""
    rows = conn.execute(text("""
        UPDATE verification.progress
           SET status = CASE WHEN retry_count + 1 >= :mx THEN 'blocked' ELSE 'pending' END,
               retry_count = retry_count + 1, claimed_by = NULL, lease_until = NULL,
               note = CASE WHEN retry_count + 1 >= :mx
                           THEN left(coalesce(note || ' / ', '') || 'lease expired ' ||
                                     (retry_count + 1) || 'x -> blocked', 2000) ELSE note END,
               updated_at = now()
         WHERE status = 'in_progress' AND lease_until < now()
        RETURNING corp_code, fiscal_year, fiscal_period, status"""),
        {"mx": MAX_RETRIES}).fetchall()
    for c, y, p, st in rows:
        if st != "blocked":
            conn.execute(text("SELECT verification.refresh_slot(:c, :y, :p)"),
                         {"c": c, "y": y, "p": p})
    return len(rows)


def own_slot() -> Slot | None:
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT corp_code, fiscal_year, fiscal_period FROM verification.progress
            WHERE status = 'in_progress' AND claimed_by = verification.actor()
            ORDER BY claimed_at LIMIT 1""")).fetchone()
    return Slot(*row) if row else None


# Model-review gate (kv machine.gate = on): a pending slot goes to the model reviewer only once
# the machine pass has looked at every pending filing at its current load and left something
# for a human eye - a finding, no usable source, or the 1% audit draw. Slots with fixed issues
# (re-check) are always eligible. Design: docs/plans/verification_machine_compare_design_2026-09-24.md
MODEL_READY_SQL = """
    ((p.status = 'has_issues' AND EXISTS (
        -- re-checks of machine-registered issues belong to `vq.py machine recheck`
        SELECT 1 FROM verification.issues i
        WHERE i.corp_code = p.corp_code AND i.fiscal_year = p.fiscal_year
          AND i.fiscal_period = p.fiscal_period AND i.scope = 'report' AND i.status = 'fixed'
          AND i.created_by NOT LIKE '%machine'))
     OR (p.status IN ('pending', 'has_issues') AND EXISTS (
        SELECT 1 FROM verification.progress_filings pf
        WHERE pf.corp_code = p.corp_code AND pf.fiscal_year = p.fiscal_year
          AND pf.fiscal_period = p.fiscal_period AND pf.status = 'pending')
        AND NOT EXISTS (
        SELECT 1 FROM verification.progress_filings pf
        LEFT JOIN verification.filing_loads fl USING (rcept_no)
        LEFT JOIN verification.machine_checks mc USING (rcept_no)
        WHERE pf.corp_code = p.corp_code AND pf.fiscal_year = p.fiscal_year
          AND pf.fiscal_period = p.fiscal_period AND pf.status = 'pending'
          AND (mc.rcept_no IS NULL OR mc.load_seq IS DISTINCT FROM fl.load_seq
               OR (mc.tool_version <> '{tool}' AND mc.verdict IN ('mismatch', 'error'))))))"""


def _model_ready_sql() -> str:
    # an older machine tool's mismatch is re-done by the machine before the model sees it
    from fin2.verification.machine_compare import TOOL_VERSION
    return MODEL_READY_SQL.format(tool=TOOL_VERSION)


def machine_gate_on(conn) -> bool:
    v = conn.execute(text("SELECT value FROM verification.kv WHERE key = 'machine.gate'")).scalar()
    return (v or "off").strip().lower() == "on"


# Slots a model reviewer may claim (before the model gate / caller filter). Shared by claim() and
# model_ready_slots() so the runner autostart counts exactly what a claim could pick.
CLAIMABLE_SQL = """
p.status IN ('pending', 'has_issues')
  AND (p.status = 'pending' OR EXISTS (
        SELECT 1 FROM verification.issues i
         WHERE i.corp_code = p.corp_code AND i.fiscal_year = p.fiscal_year
           AND i.fiscal_period = p.fiscal_period AND i.scope = 'report' AND i.status = 'fixed')
       -- a has_issues slot can still hold pending filings (no open issue of
       -- their own: a new amendment, a reload); without this they were never
       -- checked by anyone (145 filings in 123 slots, 2026-10-09)
       OR EXISTS (
        SELECT 1 FROM verification.progress_filings pf
         WHERE pf.corp_code = p.corp_code AND pf.fiscal_year = p.fiscal_year
           AND pf.fiscal_period = p.fiscal_period AND pf.status = 'pending'))"""


def model_ready_slots(conn) -> int:
    """How many slots a model reviewer could claim right now (read-only; no claim is made).
    Same filter as claim(): the claimable shape plus, when kv machine.gate = on, the model gate."""
    extra = _model_ready_sql() if machine_gate_on(conn) else "TRUE"
    return conn.execute(text(f"""
        SELECT count(*) FROM verification.progress p
        WHERE {CLAIMABLE_SQL} AND {extra}""")).scalar_one()


def claim(slot: Slot | None = None, lease_minutes: int = LEASE_MINUTES,
          where: str | None = None, exclude: list[Slot] | None = None) -> Slot | None:
    """Claim the next slot (or a named one). Priority:
    1. slots with fixed issues waiting for a re-check,
    2. pending slots that were verified before (reload / closed issue → re-compare),
    3. everything else by era → market-cap rank → latest year → latest period.
    `where` narrows the pick (the machine pass passes its own filter); without it the model
    gate applies when kv machine.gate = on.
    `exclude` skips named slots: the runner hands back full-model slots outside the hours of
    kv runner.full_model_hours (Pro plan, 2026-11-17) and must not get the same slot again.
    """
    _require("verify")
    sync_if_stale()
    with _Tx(evidence="claim") as conn:
        _reap_expired(conn)
        if slot is None:
            extra = where or (_model_ready_sql() if machine_gate_on(conn) else "TRUE")
            excluded = [str(s) for s in (exclude or [])]
            row = conn.execute(text(f"""
                SELECT p.corp_code, p.fiscal_year, p.fiscal_period
                FROM verification.progress p
                WHERE {CLAIMABLE_SQL}
                  AND {extra}
                  AND NOT (p.corp_code || ':' || p.fiscal_year || ':' || p.fiscal_period
                           = ANY(CAST(:excluded AS text[])))
                ORDER BY
                  (p.status = 'has_issues') DESC,
                  EXISTS (SELECT 1 FROM verification.progress_filings pf
                           WHERE pf.corp_code = p.corp_code AND pf.fiscal_year = p.fiscal_year
                             AND pf.fiscal_period = p.fiscal_period
                             AND pf.verified_at IS NOT NULL) DESC,
                  p.era_rank, p.corp_rank NULLS LAST, p.fiscal_year DESC, {_PERIOD_ORDER} DESC
                LIMIT 1
                FOR UPDATE SKIP LOCKED"""), {"excluded": excluded}).fetchone()
            if row is None:
                return None
            slot = Slot(*row)
        got = conn.execute(text("""
            UPDATE verification.progress
               SET status = 'in_progress', claimed_by = verification.actor(),
                   claimed_at = now(), lease_until = now() + make_interval(mins => :m),
                   updated_at = now()
             WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
               AND (status IN ('pending', 'has_issues')
                    OR (status = 'in_progress' AND claimed_by = verification.actor()))
            RETURNING 1"""), {**slot.params(), "m": lease_minutes}).fetchone()
        if got is None:
            raise VqError(f"{slot} 는 지금 점유할 수 없다(다른 세션 점유 중이거나 passed/blocked).")
        for (rcept,) in conn.execute(text("""
                SELECT rcept_no FROM verification.progress_filings
                WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
                slot.params()).fetchall():
            seq = conn.execute(text("SELECT verification.ensure_baseline(:r)"),
                               {"r": rcept}).scalar_one()
            conn.execute(text("UPDATE verification.progress_filings SET claim_load_seq = :s "
                              "WHERE rcept_no = :r"), {"s": seq, "r": rcept})
    return slot


def _slot_row(conn, slot: Slot) -> dict:
    row = conn.execute(text("""
        SELECT p.*, c.corp_name, c.market FROM verification.progress p
        JOIN corporations c USING (corp_code)
        WHERE p.corp_code = :c AND p.fiscal_year = :y AND p.fiscal_period = :p"""),
        slot.params()).mappings().fetchone()
    if row is None:
        raise VqError(f"슬롯 {slot} 없음")
    return dict(row)


def slot_detail(slot: Slot) -> dict:
    """Everything a reviewer needs for one slot, read-only."""
    with engine.connect() as conn:
        info = _slot_row(conn, slot)
        filings = [dict(r) for r in conn.execute(text("""
            SELECT pf.*, f.report_nm, f.filed_at, f.report_type,
                   fl.load_seq, fl.parser_commit, fl.scope_hashes, fl.n_lines, fl.baseline,
                   fl.loaded_at,
                   mc.verdict AS machine_verdict, mc.audit AS machine_audit,
                   mc.counts AS machine_counts, mc.findings AS machine_findings,
                   mc.tool_version AS machine_tool,
                   (mc.load_seq IS NOT DISTINCT FROM fl.load_seq) AS machine_current
            FROM verification.progress_filings pf
            JOIN filings f USING (rcept_no)
            LEFT JOIN verification.filing_loads fl USING (rcept_no)
            LEFT JOIN verification.machine_checks mc USING (rcept_no)
            WHERE pf.corp_code = :c AND pf.fiscal_year = :y AND pf.fiscal_period = :p
            ORDER BY pf.seq_in_slot, pf.rcept_no"""), slot.params()).mappings()]
        counts = conn.execute(text("""
            SELECT rcept_no, basis, statement, count(*) AS n FROM report_lines
            WHERE rcept_no = ANY(:rs) AND statement IN ('BS', 'IS', 'CF', 'SCE')
            GROUP BY 1, 2, 3"""), {"rs": [f["rcept_no"] for f in filings]}).fetchall()
        issues = [dict(r) for r in conn.execute(text("""
            SELECT issue_id, rcept_no, basis, statement, account_label, column_label,
                   db_value, source_value, source_value_raw, source_unit, error_type, status,
                   rule_id, fix_batch_id
            FROM verification.issues
            WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
              AND scope = 'report' AND status <> 'closed'
            ORDER BY issue_id"""), slot.params()).mappings()]
        # Cells already concluded "no code fix needed": the reviewer must not re-investigate
        # or re-register them (add_issues refuses while the DB value is unchanged).
        no_fix = [dict(r) for r in conn.execute(text(f"""
            SELECT i.issue_id, i.rcept_no, i.basis, i.statement, i.account_label,
                   i.column_label, i.db_value, i.source_value_raw, i.error_type,
                   left(e.evidence, 200) AS verdict
            FROM verification.issues i
            JOIN LATERAL (SELECT e.evidence FROM verification.issue_events e
                          WHERE e.issue_id = i.issue_id AND e.to_status = 'closed'
                          ORDER BY e.at DESC, e.event_id DESC LIMIT 1) e ON true
            WHERE i.corp_code = :c AND i.fiscal_year = :y AND i.fiscal_period = :p
              AND i.scope = 'report' AND i.status = 'closed' AND {_NO_FIX_CLOSE_SQL}
            ORDER BY i.issue_id"""), slot.params()).mappings()]
    by_rcept: dict[str, dict[str, int]] = {}
    for r, basis, stmt, n in counts:
        code = ("sep" if basis == "separate" else "con") + "-" + stmt.lower()
        by_rcept.setdefault(r, {})[code] = n
    for f in filings:
        f["dart_url"] = DART_URL.format(rcept=f["rcept_no"])
        f["scope_rows"] = {s: by_rcept.get(f["rcept_no"], {}).get(s)
                           for s in ALL_SCOPES if by_rcept.get(f["rcept_no"], {}).get(s)}
        now_h = f.get("scope_hashes") or {}
        old_h = f.get("verified_scope_hashes") or {}
        f["changed_since_verified"] = (
            sorted(s for s in set(now_h) | set(old_h) if now_h.get(s) != old_h.get(s))
            if old_h else None)
    # Byte-identical scopes between filings of the same slot (amendment shortcut).
    for f in filings:
        same = {}
        for g in filings:
            if g is f or g["seq_in_slot"] >= f["seq_in_slot"]:
                continue
            ident = sorted(s for s, h in (f.get("scope_hashes") or {}).items()
                           if (g.get("scope_hashes") or {}).get(s) == h)
            if ident:
                same[g["rcept_no"]] = ident
        f["identical_to_earlier"] = same
    return {"slot": info, "filings": filings, "open_issues": issues, "no_fix_cells": no_fix}


def write_review_csvs(slot: Slot, detail: dict) -> dict[str, str]:
    """Regenerate the existing review CSV (fin2/extract/review_csv.py) per filing. Read-only
    on the DB: the self-checks parse the source file in memory and store nothing."""
    from collector.db import get_session
    from fin2.audit import layer2_selfcheck as sc
    from fin2.audit import orphan_tables, row_coverage
    from fin2.extract import review_csv
    from fin2.extract.report_lines import extract_report_lines

    info = detail["slot"]
    out: dict[str, str] = {}
    with get_session() as session:
        for f in detail["filings"]:
            src = session.execute(text("""
                SELECT file_type, file_path FROM download_tasks
                WHERE rcept_no = :r AND status = 'completed' AND file_path IS NOT NULL
                ORDER BY CASE file_type WHEN 'xml' THEN 0 WHEN 'pdf' THEN 1 ELSE 2 END"""),
                {"r": f["rcept_no"]}).fetchall()
            kind, path = "none", None
            for ft, fp in src:
                if Path(fp).exists():
                    kind, path = ft or "unknown", fp
                    break
            if kind != "xml":
                # 2026-10-10: no main XML but a web-viewer print -> layer 2 was loaded from it
                # (same choice as _reload_rcept); the CSV must not say xbrl_zip / pdf
                vx = session.execute(text("SELECT viewer_xml_path FROM download_tasks "
                                          "WHERE rcept_no = :r AND viewer_xml_path IS NOT NULL LIMIT 1"),
                                     {"r": f["rcept_no"]}).scalar()
                if vx and Path(vx).exists():
                    kind, path = "viewer_xml", vx
            rows = sc.load_rows(session, f["rcept_no"])
            checks = sc.run_checks(session, f["rcept_no"], corp_code=info["corp_code"],
                                   fiscal_period=info["fiscal_period"], rows=rows)
            missing = None
            if kind in ("xml", "viewer_xml"):
                from fin2.extract.sce_dated_anchors import load_prior_evidence
                prior_bs, prior_is = load_prior_evidence(session, info["corp_code"], f["rcept_no"])
                lines = extract_report_lines(
                    path, rcept_no=f["rcept_no"], corp_code=info["corp_code"],
                    report_fiscal_year=info["fiscal_year"],
                    report_fiscal_period=info["fiscal_period"], include_notes=False,
                    prior_balances=prior_bs, prior_income=prior_is)
                checks.append(orphan_tables.check(path))
                missing, row_check = row_coverage.scan(path, lines)
                checks.append(row_check)
            csv, _ = review_csv.generate(
                session, rcept_no=f["rcept_no"], corp_code=info["corp_code"],
                corp_name=info["corp_name"], market=info["market"],
                corp_rank=info["corp_rank"], report_type=f["report_type"],
                report_nm=f["report_nm"], fiscal_year=info["fiscal_year"],
                fiscal_period=info["fiscal_period"], filed_at=f["filed_at"],
                source_kind=kind, checks=checks, reloaded_at=f.get("loaded_at"),
                root=REPO_ROOT / "layer2_review", db_rows=rows, source_only_rows=missing)
            out[f["rcept_no"]] = str(csv)
            session.rollback()
    return out


# ═══════════════════════════════ verdicts ═══════════════════════════════
def _own_claim(conn, slot: Slot) -> None:
    ok = conn.execute(text("""
        SELECT verification.actor_role() = 'admin' OR (status = 'in_progress'
               AND claimed_by = verification.actor())
        FROM verification.progress
        WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
        slot.params()).scalar()
    if not ok:
        raise VqError(f"{slot} 는 이 세션이 점유한 슬롯이 아니다 — `vq.py next` 로 점유 후 진행.")


def _filing(conn, rcept: str) -> dict:
    row = conn.execute(text("""
        SELECT pf.*, fl.load_seq, fl.scope_hashes FROM verification.progress_filings pf
        LEFT JOIN verification.filing_loads fl USING (rcept_no)
        WHERE pf.rcept_no = :r"""), {"r": rcept}).mappings().fetchone()
    if row is None:
        raise VqError(f"{rcept} 는 검증 대상 필링이 아니다")
    return dict(row)


def _check_version(f: dict) -> None:
    if f["claim_load_seq"] is not None and f["load_seq"] != f["claim_load_seq"]:
        raise VqError(
            f"{f['rcept_no']} 는 점유 이후 재적재됐다(load_seq {f['claim_load_seq']} → "
            f"{f['load_seq']}). `vq.py show` 로 바뀐 scope 를 확인하고 다시 대조할 것.")


def _scope_code(basis: str, statement: str) -> str:
    st = "is" if statement in ("IS", "CIS") else statement.lower()
    return ("sep" if basis == "separate" else "con") + "-" + st


def _carry_twin_issues(conn, f: dict) -> list[dict]:
    """Byte-identical scopes are not compared again (verify_prompt, amendment shortcut), so a
    filing whose scope equals an earlier filing's in the same slot inherits that filing's
    unresolved issues on the scope: the same load carries the same defect (2026-10-10 run 3705 —
    20151202000271 passed beside its twin 20151202000250 with 19 open CF sign issues). The issue
    is registered on this filing too, so the fix side reloads both. Returns the copies made."""
    mine = f.get("scope_hashes") or {}
    if not mine:
        return []
    earlier = conn.execute(text("""
        SELECT pf.rcept_no, fl.scope_hashes FROM verification.progress_filings pf
        JOIN verification.filing_loads fl USING (rcept_no)
        WHERE pf.corp_code = :c AND pf.fiscal_year = :y AND pf.fiscal_period = :p
          AND pf.seq_in_slot < :s AND pf.rcept_no <> :r"""),
        {"c": f["corp_code"], "y": f["fiscal_year"], "p": f["fiscal_period"],
         "s": f["seq_in_slot"], "r": f["rcept_no"]}).fetchall()
    out: list[dict] = []
    for twin, hashes in earlier:
        same = {s for s, h in (hashes or {}).items() if mine.get(s) == h}
        if not same:
            continue
        for it in conn.execute(text(f"""
                SELECT issue_id, {', '.join(_ISSUE_FIELDS)} FROM verification.issues
                WHERE rcept_no = :t AND scope = 'report' AND status <> 'closed' ORDER BY issue_id"""),
                {"t": twin}).mappings():
            if _scope_code(it["basis"], it["statement"]) not in same:
                continue
            row = {k: it[k] for k in _ISSUE_FIELDS}
            if _active_issue(conn, f["rcept_no"], row) is not None:
                continue
            row["evidence"] = (f"[쌍둥이 {twin} #{it['issue_id']}] {it['evidence'] or ''}")[:2000]
            row.update(c=f["corp_code"], y=f["fiscal_year"], p=f["fiscal_period"], r=f["rcept_no"],
                       url=DART_URL.format(rcept=f["rcept_no"]))
            conn.execute(text("SELECT set_config('verification.evidence', :e, true)"),
                         {"e": row["evidence"]})
            new_id = conn.execute(text("""
                INSERT INTO verification.issues
                    (corp_code, fiscal_year, fiscal_period, rcept_no, basis, statement,
                     account_label, column_label, db_label, db_row_order, db_value,
                     source_value, source_value_raw, source_unit, error_type, evidence,
                     rule_id, dart_url)
                VALUES (:c, :y, :p, :r, :basis, :statement, :account_label, :column_label,
                        :db_label, :db_row_order, :db_value, :source_value, :source_value_raw,
                        :source_unit, :error_type, :evidence, :rule_id, :url)
                RETURNING issue_id"""), row).scalar_one()
            out.append({"issue_id": new_id, "from_rcept": twin, "from_issue_id": it["issue_id"]})
    return out


def pass_filing(rcept: str, scopes: list[str], note: str | None) -> dict:
    _require("verify")
    with _Tx(evidence=note or "pass") as conn:
        f = _filing(conn, rcept)
        slot = Slot(f["corp_code"], f["fiscal_year"], f["fiscal_period"])
        _own_claim(conn, slot)
        _check_version(f)
        loaded = sorted((f["scope_hashes"] or {}).keys())
        given = sorted(set(scopes))
        if not loaded:
            raise VqError(f"{rcept} 는 적재된 scope 가 없다 — 원문에 표가 없으면 "
                          f"`vq.py skip --rcept {rcept} --note ...` 로 처리.")
        unknown = [s for s in given if s not in ALL_SCOPES]
        if unknown:
            raise VqError(f"알 수 없는 scope {unknown} — 사용 가능: {', '.join(ALL_SCOPES)}")
        if given != loaded:
            raise VqError(
                f"--verified-scopes 가 실제 적재 scope 와 다르다.\n"
                f"  적재됨: {','.join(loaded)}\n  입력:   {','.join(given)}\n"
                f"  빠짐: {sorted(set(loaded) - set(given))}  남음: {sorted(set(given) - set(loaded))}\n"
                f"적재된 scope 는 전부 원문과 대조해야 pass 할 수 있다(8scope 전체대조 규약).")
        carried = _carry_twin_issues(conn, f)
        n_open = conn.execute(text(
            "SELECT count(*) FROM verification.issues WHERE rcept_no = :r AND scope = 'report' "
            "AND status <> 'closed'"),
            {"r": rcept}).scalar_one()
        if n_open:
            twin = (f" (내용이 같은 앞선 필링의 미해결 이슈 {len(carried)}건을 이 필링에 옮겨 등록함: "
                    f"{', '.join(sorted({c['from_rcept'] for c in carried}))})" if carried else "")
            if carried:
                return {"rcept_no": rcept, "status": "has_issues", "carried_from_twin": carried,
                        "message": f"{rcept} 에 미해결 이슈 {n_open}건{twin} — pass 하지 않음"
                                   f"(`vq.py done` 으로 슬롯 종료)."}
            raise VqError(f"{rcept} 에 미해결 이슈 {n_open}건 — pass 불가(`vq.py done` 으로 슬롯 종료).")
        conn.execute(text("""
            UPDATE verification.progress_filings
               SET status = 'passed', verified_load_seq = :s, verified_scopes = CAST(:sc AS text[]),
                   verified_scope_hashes = CAST(:h AS jsonb), verified_at = now(),
                   verified_by = verification.actor(), note = :n, updated_at = now()
             WHERE rcept_no = :r"""),
            {"r": rcept, "s": f["load_seq"], "sc": given,
             "h": json.dumps(f["scope_hashes"]), "n": (note or "")[:2000] or None})
    return {"rcept_no": rcept, "status": "passed", "scopes": given}


def skip_filing(rcept: str, note: str) -> dict:
    _require("verify")
    if not note:
        raise VqError("skip 에는 --note(사유)가 필수")
    with _Tx(evidence=note) as conn:
        f = _filing(conn, rcept)
        _own_claim(conn, Slot(f["corp_code"], f["fiscal_year"], f["fiscal_period"]))
        conn.execute(text("""
            UPDATE verification.progress_filings SET status = 'skipped', verified_at = now(),
                   verified_by = verification.actor(), note = :n, updated_at = now()
             WHERE rcept_no = :r"""), {"r": rcept, "n": note[:2000]})
    return {"rcept_no": rcept, "status": "skipped"}


_ISSUE_FIELDS = ("basis", "statement", "account_label", "column_label", "db_label",
                 "db_row_order", "db_value", "source_value", "source_value_raw", "source_unit",
                 "error_type", "evidence", "rule_id")


def _prior_no_fix(conn, rcept: str, row: dict) -> dict | None:
    """The latest closed issue on the same cell whose closing recorded a no-fix verdict, if the
    DB value observed now is the one that verdict was about (a reload that changed the value
    makes it a new observation again)."""
    hit = conn.execute(text(f"""
        SELECT i.issue_id, i.error_type, e.evidence
        FROM verification.issues i
        JOIN LATERAL (SELECT e.evidence FROM verification.issue_events e
                      WHERE e.issue_id = i.issue_id AND e.to_status = 'closed'
                      ORDER BY e.at DESC, e.event_id DESC LIMIT 1) e ON true
        WHERE i.rcept_no = :r AND i.scope = 'report' AND i.basis = :b AND i.statement = :s
          AND i.account_label = :a AND coalesce(i.column_label, '') = coalesce(:cl, '')
          AND i.status = 'closed'
          AND i.db_value IS NOT DISTINCT FROM CAST(:v AS numeric)
          AND {_NO_FIX_CLOSE_SQL}
        ORDER BY i.issue_id DESC LIMIT 1"""),
        {"r": rcept, "b": row["basis"], "s": row["statement"], "a": row["account_label"],
         "cl": row.get("column_label"), "v": row.get("db_value")}).mappings().fetchone()
    return dict(hit) if hit else None


_SOURCE_UNITS = ("원", "천원", "백만원", "억원")


def _identity_column_label(label: str | None) -> str:
    """source_defect column label: '<col> @ <date> #항등식' (SCE) or '#항등식' - whatever tail the
    reviewer typed ('#롤포워드', '# 항등식') is replaced, so the key is the same for every model."""
    base = re.sub(r"\s*#.*$", "", label or "").strip()
    return f"{base} #항등식" if base else "#항등식"


def _active_issue(conn, rcept: str, row: dict) -> int | None:
    """An issue that is not closed on the same cell (ux_vissues_active_cell key)."""
    return conn.execute(text("""
        SELECT issue_id FROM verification.issues
        WHERE rcept_no = :r AND scope = 'report' AND basis = :b AND statement = :s
          AND account_label = :a
          AND coalesce(column_label, '') = coalesce(:cl, '') AND status <> 'closed'
        LIMIT 1"""), {"r": rcept, "b": row["basis"], "s": row["statement"],
                      "a": row["account_label"], "cl": row.get("column_label")}).scalar()


def add_issues(rcept: str, items: list[dict], suppressed: list | None = None,
               already: list | None = None) -> list[int]:
    """Register one or more cell mismatches for a filing of the claimed slot.

    An item on a cell the fix side already concluded "no code fix needed" for (and whose DB
    value is still the same) is not registered; it is appended to `suppressed` instead, so
    the same finding stops bouncing between verify and fix. To dispute that verdict, reopen
    the old issue (`vq.py reopen <id> --evidence ...`) rather than registering a new one."""
    _require("verify")
    ids = []
    with _Tx() as conn:
        f = _filing(conn, rcept)
        slot = Slot(f["corp_code"], f["fiscal_year"], f["fiscal_period"])
        _own_claim(conn, slot)
        _check_version(f)
        # 2026-10-10 (run 3703): a reviewer re-registered 'whole filing not loaded' on a zero-row
        # filing that already carried that issue under another first-row label. A zero-row filing
        # with an active missing_row takes no further missing_row (reported in `already`).
        zero_row_dup = conn.execute(text("""
            SELECT issue_id FROM verification.issues WHERE rcept_no = :r AND scope = 'report'
               AND error_type = 'missing_row' AND status IN ('open', 'reopened', 'fixing', 'fixed')
               AND NOT EXISTS (SELECT 1 FROM report_lines WHERE rcept_no = :r)
            ORDER BY issue_id LIMIT 1"""), {"r": rcept}).scalar()
        seen_keys: set[tuple] = set()
        for it in items:
            if zero_row_dup and it.get("error_type") == "missing_row":
                if already is not None:
                    already.append({"account_label": it.get("account_label"),
                                    "column_label": it.get("column_label"), "issue_id": zero_row_dup})
                continue
            bad = set(it) - set(_ISSUE_FIELDS)
            if bad:
                raise VqError(f"알 수 없는 이슈 필드 {sorted(bad)}")
            for req in ("basis", "statement", "account_label", "error_type"):
                if not it.get(req):
                    raise VqError(f"이슈 필드 {req} 필수")
            row = {k: it.get(k) for k in _ISSUE_FIELDS}
            if row.get("statement") == "CIS":
                # report_lines keeps 포괄손익 under IS; a CIS issue missed recheck and the
                # duplicate checks (71 such issues, 2026-10-09)
                row["statement"] = "IS"
            if not row.get("db_label"):
                # camp_run disambiguates a duplicate SCE label by appending "[period]" to
                # account_label for the unique index; without db_label, recheck's exact-match
                # lookup would compare that suffix against label_raw and always miss (see
                # _strip_label_disambiguator).
                row["db_label"] = _strip_label_disambiguator(row["account_label"])
            row["column_label"] = _strip_column_label_prefix(row.get("column_label"))
            if row.get("error_type") == "source_defect":
                row["column_label"] = _identity_column_label(row.get("column_label"))
            elif row.get("error_type") == "label_mismatch":
                # a row issue (XBRL labels: one per table) - no column, so every model gives one key
                row["column_label"] = None
            if row.get("source_unit") and row["source_unit"] not in _SOURCE_UNITS:
                # foreign presentation currency ('천 USD'): the column only takes KRW units
                row["evidence"] = f"표시통화 {row['source_unit']} · {row.get('evidence') or ''}"
                row["source_unit"] = None
            if not (row.get("evidence") or "").startswith("["):
                # a reviewer-typed '(#2)' is noise (the column already names the block); only
                # tool-built items ([확인 …]/[machine …]) carry the numbering
                row["account_label"] = re.sub(r"\s*\(#\d+\)$", "", row["account_label"]) or row["account_label"]
            # the same label twice in one submission (a label repeated in one table): number the
            # later ones like the machine does, instead of failing the whole submission
            key = (row["basis"], row["statement"], row["account_label"], row.get("column_label") or "")
            n, base = 2, row["account_label"]
            while key in seen_keys:
                row["account_label"] = f"{base[:280]} (#{n})"
                key = (row["basis"], row["statement"], row["account_label"], row.get("column_label") or "")
                n += 1
            seen_keys.add(key)
            active = _active_issue(conn, rcept, row)
            if active is not None:
                # an unresolved issue already sits on this cell: not a new observation
                if already is not None:
                    already.append({"account_label": row["account_label"],
                                    "column_label": row["column_label"], "issue_id": active})
                continue
            prior = _prior_no_fix(conn, rcept, row)
            if prior is not None:
                if suppressed is not None:
                    suppressed.append({"account_label": row["account_label"],
                                       "column_label": row["column_label"],
                                       "db_value": row.get("db_value"),
                                       "prior_issue_id": prior["issue_id"],
                                       "prior_verdict": (prior["evidence"] or "")[:300]})
                continue
            row.update(slot.params(), r=rcept, url=DART_URL.format(rcept=rcept))
            conn.execute(text("SELECT set_config('verification.evidence', :e, true)"),
                         {"e": (it.get("evidence") or "")[:2000]})
            ids.append(conn.execute(text("""
                INSERT INTO verification.issues
                    (corp_code, fiscal_year, fiscal_period, rcept_no, basis, statement,
                     account_label, column_label, db_label, db_row_order, db_value,
                     source_value, source_value_raw, source_unit, error_type, evidence,
                     rule_id, dart_url)
                VALUES (:c, :y, :p, :r, :basis, :statement, :account_label, :column_label,
                        :db_label, :db_row_order, :db_value, :source_value, :source_value_raw,
                        :source_unit, :error_type, :evidence, :rule_id, :url)
                RETURNING issue_id"""), row).scalar_one())
    return ids


def done(slot: Slot | None = None) -> dict:
    """Release the claimed slot; its status is derived from filings + open issues."""
    _require("verify")
    slot = slot or own_slot()
    if slot is None:
        raise VqError("점유 중인 슬롯이 없다")
    with _Tx(evidence="done") as conn:
        _own_claim(conn, slot)
        conn.execute(text("""
            UPDATE verification.progress
               SET status = 'pending', claimed_by = NULL, lease_until = NULL, updated_at = now()
             WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""), slot.params())
        conn.execute(text("SELECT verification.refresh_slot(:c, :y, :p)"), slot.params())
        st = conn.execute(text("""
            SELECT status FROM verification.progress
            WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
            slot.params()).scalar_one()
        left = conn.execute(text("""
            SELECT array_agg(rcept_no) FROM verification.progress_filings
            WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
              AND status = 'pending'"""), slot.params()).scalar()
    outcome = {"passed": "passed", "has_issues": "has_issues"}.get(st, "incomplete")
    return {"slot": str(slot), "status": st, "outcome": outcome, "unverified": left or []}


def release(slot: Slot, *, failed: bool, note: str | None = None) -> dict:
    """Runner-side release after a run that did not call `done` (crash/timeout)."""
    with _Tx(evidence=note or "runner release") as conn:
        row = conn.execute(text("""
            UPDATE verification.progress
               SET status = CASE WHEN :f AND retry_count + 1 >= :mx THEN 'blocked'
                                 ELSE 'pending' END,
                   retry_count = retry_count + CASE WHEN :f THEN 1 ELSE 0 END,
                   claimed_by = NULL, lease_until = NULL,
                   note = CASE WHEN :n IS NULL THEN note ELSE left(:n, 2000) END,
                   updated_at = now()
             WHERE corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
               AND status = 'in_progress'
            RETURNING status"""), {**slot.params(), "f": failed, "mx": MAX_RETRIES,
                                   "n": note}).fetchone()
        if row and row[0] != "blocked":
            conn.execute(text("SELECT verification.refresh_slot(:c, :y, :p)"), slot.params())
    return {"slot": str(slot), "status": row[0] if row else None}


def slot_status(slot: Slot) -> str:
    with engine.connect() as conn:
        return _slot_row(conn, slot)["status"]


# ═══════════════════════════════ recheck (verify) ═══════════════════════════════
# '[period]' (camp_run) or ' (#2)' (machine issues-json: same label repeated in one scope)
_LABEL_DISAMBIG_RE = re.compile(r"\s*(?:\[[^\[\]]+\]|\(#\d+\))$")


def _strip_label_disambiguator(label: str) -> str | None:
    """Undo a period/block annotation account_label may carry to satisfy the duplicate-label
    unique index (e.g. '당기순이익(손실) [2022.01.01~2022.12.31]', added when the same label
    repeats across SCE year blocks) — report_lines.label_raw never has that suffix, so matching
    on the raw account_label always misses and _current_db_value reports a false "None"
    (confirmed false reopen: 알테오젠 8건 + 카카오 13건, 2026-09-26)."""
    stripped = _LABEL_DISAMBIG_RE.sub("", label)
    return stripped if stripped and stripped != label else None


def _strip_column_label_prefix(label: str | None) -> str | None:
    """Some camp_run issues write column_label as '열=<path>' for readability — report_lines.
    col_label never carries that prefix, so the exact-match lookup misses (same 카카오 사례)."""
    if label and label.startswith("열="):
        return label[len("열="):]
    return label


# camp_run also annotates column_label with the period/block of the cell, because the same
# (account_label, column_label) repeats across SCE period blocks and the unique index would
# otherwise reject the second issue. report_lines.col_label never carries any of these.
# Observed forms (verification.issues, 2026-09-26):
#   '[Q1-2016] 열=자본 [member] (총계)'               leading period tag
#   '열=자본 [member] | 구간=2017.01.01~2017.03.31'   ' | 구간=…' suffix
#   '자본|2016-03-31(Q1비교표시)'                      '|<date>…' suffix
#   '열=자본 [member] (기초자본(2015-12-31) 블록)'     trailing '(…블록/구간/총계/비교…)'
#   '… (총계); 세부 자기주식처분이익 …'                 '; 세부 …' remark
#   '자본자본 합계 @ 2016.12.31 (기말자본)'             ' @ <date> (…)' suffix
_COL_TAG_PREFIX_RE = re.compile(r"^\[[^\[\]]+\]\s*")
_COL_REMARK_RE = re.compile(r"\s*(?:;\s*세부.*|#항등식)$")
_COL_PERIOD_SUFFIX_RE = re.compile(r"\s*(?:\|\s*구간\s*=.*|\|\s*\d{4}[-.]\d{2}[-.]\d{2}.*|@\s*\d{4}[-.]\d{2}[-.]\d{2}.*)$")
_COL_PAREN_ANNOT_RE = re.compile(
    r"\s*\((?:[^()]|\([^()]*\))*(?:블록|구간|총계|비교|기말자본)(?:[^()]|\([^()]*\))*\)$")


def _normalize_column_label(label: str | None) -> str | None:
    """Strip camp_run's period/block annotations (see the forms above) off an issue
    column_label. Returns None when nothing was stripped, so callers only take this path as a
    fallback after the exact match missed — a genuine col_label that happens to end in a
    parenthesis (e.g. '미처분이익잉여금(미처리결손금)') is never rewritten on the exact path."""
    if not label:
        return None
    out = _strip_column_label_prefix(_COL_TAG_PREFIX_RE.sub("", label.strip()))
    prev = None
    while prev != out:
        prev = out
        out = _COL_REMARK_RE.sub("", out)
        out = _COL_PERIOD_SUFFIX_RE.sub("", out)
        out = _COL_PAREN_ANNOT_RE.sub("", out).strip()
    out = _strip_column_label_prefix(out)
    return out if out and out != _strip_column_label_prefix(label) else None


def _compact_column_label(label: str) -> str:
    return re.sub(r"[\s>]", "", label)


# Income-tax-expense line as camp_run writes it from the DART web view ('법인세비용',
# '법인세비용(수익)', '계속영업법인세비용', ...), compared with spaces removed.
_TAX_EXPENSE_ISSUE_LABEL_RE = re.compile(r"(계속영업)?법인세(비용|수익)(\((수익|비용)\))?")


def _xbrl_tax_label_fallback(conn, params: dict) -> str | None:
    """The DB label of the IS tax-expense row when the issue's label names no DB row at all.

    XBRL-extracted filings store that row under the taxonomy label ('법인세비용, 계속영업'),
    not the printed one, so the exact label_raw lookup returned None and camp_run reopened
    8 missing_row issues whose value was already right (엘앤에프 20151104000116, 한화엔진
    20150515002710, 대한광통신 20170818000262/20160816002050, 2026-09-26). The row is found by
    its concept (source_ref '…/IncomeTaxExpenseContinuingOperations') and only when that
    names exactly one label — never a guess."""
    if params["s"] != "IS" or not _TAX_EXPENSE_ISSUE_LABEL_RE.fullmatch(params["l"].replace(" ", "")):
        return None
    if conn.execute(text("""
            SELECT EXISTS (SELECT 1 FROM report_lines
            WHERE rcept_no = :r AND basis = :b AND statement = :s AND label_raw = :l)"""),
            params).scalar():
        return None
    labels = [r[0] for r in conn.execute(text("""
        SELECT DISTINCT label_raw FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = :s
          AND source_ref LIKE '%/IncomeTaxExpenseContinuingOperations'"""), params)]
    return labels[0] if len(labels) == 1 else None


def _resolve_issue_cell(conn, issue: dict) -> tuple[dict, str | None] | None:
    """(query params, col_label) of the report_lines cell an issue points at, or None when no
    DB column can be identified.

    column_label is matched in three steps, each only when the previous one found nothing:
    exact (after the '열=' prefix) → annotation-stripped exact (`_normalize_column_label`) →
    whitespace/'>'-insensitive leaf match ('자본 합계' vs DB '자본>자본 합계'), the last one only
    when it names exactly one DB column. An ambiguous or empty match gives None, as before —
    the fallback never guesses a column (false close is worse than false reopen)."""
    label = issue["db_label"] or _strip_label_disambiguator(issue["account_label"]) or issue["account_label"]
    params = {"r": issue["rcept_no"], "b": issue["basis"],
              "s": "IS" if issue["statement"] == "CIS" else issue["statement"], "l": label}
    params["l"] = _xbrl_tax_label_fallback(conn, params) or label
    exists_sql = text("""
        SELECT EXISTS (SELECT 1 FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = :s AND label_raw = :l
          AND (CAST(:cl AS text) IS NULL OR col_label = :cl))""")
    # report_lines.col_label is NULL for BS/IS/CF (only the current column is loaded): a column
    # label on such an issue (machine issues-json used to put the source header there, '#항등식'
    # on identity issues) can only make the lookup miss
    col_label = _strip_column_label_prefix(issue["column_label"]) if issue["statement"] == "SCE" else None
    if conn.execute(exists_sql, {**params, "cl": col_label}).scalar():
        return params, col_label
    if col_label is None:
        return None

    normalized = _normalize_column_label(issue["column_label"])
    if normalized is not None and conn.execute(exists_sql, {**params, "cl": normalized}).scalar():
        return params, normalized

    key = _compact_column_label(normalized or col_label)
    db_cols = [r[0] for r in conn.execute(text("""
        SELECT DISTINCT col_label FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = :s AND label_raw = :l
          AND col_label IS NOT NULL"""), params)]
    hits = ([c for c in db_cols if _compact_column_label(c) == key]
            or [c for c in db_cols if c.rsplit(">", 1)[-1].replace(" ", "") == key])
    return (params, hits[0]) if len(hits) == 1 else None


_DATE_IN_LABEL_RE = re.compile(r"\d{4}[-.]\s*\d{1,2}[-.]\s*\d{1,2}")


def _current_db_value(conn, issue: dict):
    """Current report_lines values of the issue cell (all period blocks, row_order order).
    R212: the exact value (fractional EPS 13.42) when the loader kept one, else value_won."""
    cell = _resolve_issue_cell(conn, issue)
    if cell is None:
        return None
    params, col_label = cell
    return conn.execute(text("""
        SELECT array_agg(COALESCE(value_exact, value_won) ORDER BY row_order) FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = :s AND label_raw = :l
          AND (CAST(:cl AS text) IS NULL OR col_label = :cl)"""),
        {**params, "cl": col_label}).scalar()


def _current_db_blocks(conn, issue: dict) -> list[str] | None:
    """SCE only: each current value tagged with the period block it sits in, so the reviewer
    can tell "value moved to the right block" from "value still in the wrong block".

    A bare value array cannot: SCE repeats one label per period block, and camp_run reopened
    fixed period_misassign issues whose value was present — just in a different (correct)
    block (롯데케미칼 20160816002306 #84430~84433, 2026-09-26). The block is named by the
    first following row whose label carries a date and '기말' (XBRL '기말자본 (기말)
    (2014-12-31)', HTML '2020.12.31 (기말자본)'); the XBRL 기초 row's date is the
    extractor's block key, not the opening date, so it is not used."""
    if issue["statement"] != "SCE":
        return None
    cell = _resolve_issue_cell(conn, issue)
    if cell is None:
        return None
    params, col_label = cell
    cells = conn.execute(text("""
        SELECT row_order, COALESCE(value_exact, value_won) FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = :s AND label_raw = :l
          AND (CAST(:cl AS text) IS NULL OR col_label = :cl)
        ORDER BY row_order"""), {**params, "cl": col_label}).fetchall()
    closings = [(ro, lbl) for ro, lbl in conn.execute(text("""
        SELECT DISTINCT row_order, label_raw FROM report_lines
        WHERE rcept_no = :r AND basis = :b AND statement = 'SCE' AND row_order IS NOT NULL
          AND label_raw LIKE '%기말%'
        ORDER BY row_order"""), params).fetchall() if _DATE_IN_LABEL_RE.search(lbl)]
    out = []
    for ro, value in cells:
        block = next((_DATE_IN_LABEL_RE.search(lbl).group(0) for c_ro, lbl in closings
                      if ro is not None and c_ro > ro), None)
        out.append(f"{value} (~{block} 블록)" if block else f"{value} (블록 미상)")
    return out


def recheck_list(slot: Slot | None = None) -> list[dict]:
    with engine.connect() as conn:
        # machine-registered issues are re-checked by `vq.py machine recheck`, not the model
        q = """SELECT * FROM verification.issues WHERE status = 'fixed' AND scope = 'report'
               AND created_by NOT LIKE '%machine'"""
        params: dict = {}
        if slot:
            q += " AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"
            params = slot.params()
        rows = [dict(r) for r in conn.execute(text(q + " ORDER BY issue_id"), params).mappings()]
        for r in rows:
            r["db_value_now"] = _current_db_value(conn, r)
            r["db_blocks_now"] = _current_db_blocks(conn, r)
            # ★2026-09-30 — 이 이슈가 이미 몇 번 reopened였는지 verify 쪽에도 보여준다.
            # 반복 reopen은 진짜 재발보다 recheck 쪽 오판(거짓 reopen) 신호일 수 있다 —
            # 그때마다 fix가 처음부터 재조사하는 낭비를 막으려면 verify가 먼저 의심해야 한다.
            r["reopen_count"] = conn.execute(text("""
                SELECT count(*) FROM verification.issue_events
                WHERE issue_id = :i AND to_status = 'reopened'"""), {"i": r["issue_id"]}).scalar_one()
    return rows


def transition(issue_id: int, to: str, evidence: str | None) -> dict:
    with _Tx(evidence=evidence) as conn:
        row = conn.execute(text("""
            UPDATE verification.issues SET status = :t WHERE issue_id = :i
            RETURNING issue_id, status, corp_code, fiscal_year, fiscal_period"""),
            {"i": issue_id, "t": to}).mappings().fetchone()
        if row is None:
            raise VqError(f"이슈 #{issue_id} 없음")
    return dict(row)


# ═══════════════════════════════ fix side ═══════════════════════════════
def fix_queue(scope: str = "report") -> dict:
    with engine.connect() as conn:
        groups = [dict(r) for r in conn.execute(text(f"""
            SELECT i.error_type, et.label_ko, count(*) AS n_issues,
                   count(DISTINCT i.rcept_no) AS n_filings, count(DISTINCT i.corp_code) AS n_corps,
                   count(*) FILTER (WHERE i.status = 'reopened') AS n_reopened,
                   -- ★2026-09-30 (batch #59 실사례) — --exclude 로 '코드수정 불필요' 반려된
                   -- 이슈가 open 으로 fix_queue 에 재등장해 신규 결함처럼 보이는 걸 미리 표시.
                   -- 이 카운트가 n_issues 대부분이면 새 배치 만들지 말고 verify 의 withdraw
                   -- 를 먼저 기다릴 것(issues --type 으로 개별 반려 사유 확인).
                   count(*) FILTER (
                       WHERE EXISTS (
                           SELECT 1 FROM verification.issue_events e
                           WHERE e.issue_id = i.issue_id AND e.to_status = 'open'
                             AND e.evidence LIKE 'fix_batch:%released (not fixed):%')
                   ) AS n_released_fp,
                   min(i.issue_id) AS first_issue
            FROM verification.issues i JOIN verification.error_types et ON et.code = i.error_type
            WHERE i.status IN ('open', 'reopened') AND i.fix_batch_id IS NULL AND i.scope = :sc
              AND NOT {_PENDING_WITHDRAW_SQL} AND NOT {_HELD_SQL}
            GROUP BY 1, 2 ORDER BY n_issues DESC"""), {"sc": scope}).mappings()]
        pending_withdraw = conn.execute(text(f"""
            SELECT count(*) FROM verification.issues i
            WHERE i.status = 'open' AND i.scope = :sc AND {_PENDING_WITHDRAW_SQL}"""),
            {"sc": scope}).scalar_one()
        held = [dict(r) for r in conn.execute(text(f"""
            SELECT i.error_type, count(*) AS n
            FROM verification.issues i
            WHERE i.status IN ('open', 'reopened') AND i.fix_batch_id IS NULL AND i.scope = :sc
              AND NOT {_PENDING_WITHDRAW_SQL} AND {_HELD_SQL}
            GROUP BY 1 ORDER BY 2 DESC"""), {"sc": scope}).mappings()]
        batches = [dict(r) for r in conn.execute(text("""
            SELECT b.batch_id, b.error_type, b.rule_id, b.title, b.status, b.created_at,
                   (SELECT count(*) FROM verification.issues i WHERE i.fix_batch_id = b.batch_id
                     AND i.status = 'fixing') AS n_fixing,
                   (SELECT count(*) FROM verification.batch_targets t
                     WHERE t.batch_id = b.batch_id AND t.status IN ('pending', 'deferred'))
                     AS n_to_reload,
                   (SELECT count(*) FROM verification.batch_targets t
                     WHERE t.batch_id = b.batch_id AND t.status = 'failed') AS n_failed,
                   (SELECT count(*) FROM verification.decisions d WHERE d.batch_id = b.batch_id
                     AND d.status = 'answered'
                     AND d.answered_at > coalesce(b.updated_at, b.created_at)) AS n_answered
            FROM verification.fix_batches b
            WHERE b.status IN ('open', 'waiting_decision', 'reloading') AND b.scope = :sc
            ORDER BY n_answered DESC, b.status = 'reloading' DESC, b.batch_id"""),
            {"sc": scope}).mappings()]
        decisions = [dict(r) for r in conn.execute(text("""
            SELECT decision_id, category, batch_id, question, status, answer_key, answer_text,
                   answered_at FROM verification.decisions
            WHERE status = 'pending' OR (status = 'answered' AND answered_at > now() - interval '3 days')
            ORDER BY decision_id DESC LIMIT 20""")).mappings()]
    return {"groups": groups, "batches": batches, "decisions": decisions,
            "pending_withdraw": pending_withdraw, "held": held}


def issues_of_type(error_type: str, statuses=("open", "reopened"), held: bool = False,
                   scope: str = "report") -> list[dict]:
    """★2026-09-30(사용자 지시) — `reopened`은 fix_queue()에서 순수 신규 `open`과 구분 없이
    섞여 나온다. fix가 "이걸 이미 한 번 고쳤었다"는 걸 모른 채 매번 처음부터 재조사하는
    일이 반복됐다(recheck의 거짓 reopen 버그가 특히 여러 번 재발 — 메모리 다수 기록).
    `issues.fixed_parser_commit`/`fixed_load_seq`(직전 fix 시도의 흔적, transition()이
    status만 바꾸므로 reopened 이후에도 남아있음)에 더해, `issue_events`에서 이 이슈가
    지금까지 몇 번 reopened 됐고 마지막 reopen 사유가 뭐였는지를 같이 반환한다 — 같은
    문제를 몇 번째 보는 건지 첫눈에 보이게 한다.

    ★같은 날 후속 발견 — `open`도 똑같이 반복된다. batch #59("R201-b mc5 SCE 주석열 오프셋
    오탐 225건 — 원문결함 아님·DB 정상, 코드수정 불필요")가 `--exclude`로 정확히 풀어줬는데,
    풀린 이슈는 그냥 `open`(신규 이슈와 구분 안 됨)으로 fix_queue 에 바로 재등장해 다음
    세션이 또 새 배치를 만들 뻔했다. `batch_mark_fixed`의 exclude 경로가 남기는
    `fix_batch:<N> released (not fixed): <note>` 형태의 evidence(action='transition',
    to_status='open')를 찾아 이미 "코드수정 불필요"로 결론난 적이 있는지 같이 반환한다 —
    이 건은 fix가 다시 배치화할 게 아니라 verify가 `withdraw`로 닫아야 하는 대상이다."""
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(f"""
            SELECT i.*, c.corp_name,
                   coalesce(h.reopen_count, 0) AS reopen_count,
                   h.last_reopen_at, h.last_reopen_evidence, h.last_reopen_actor,
                   h.released_at, h.released_batch_id, h.released_note
            FROM verification.issues i
            JOIN corporations c USING (corp_code)
            LEFT JOIN LATERAL (
                SELECT count(*) FILTER (WHERE e.to_status = 'reopened') AS reopen_count,
                       max(e.at) FILTER (WHERE e.to_status = 'reopened') AS last_reopen_at,
                       (array_agg(e.evidence ORDER BY e.at DESC)
                        FILTER (WHERE e.to_status = 'reopened'))[1] AS last_reopen_evidence,
                       (array_agg(e.actor ORDER BY e.at DESC)
                        FILTER (WHERE e.to_status = 'reopened'))[1] AS last_reopen_actor,
                       max(e.at) FILTER (WHERE e.to_status = 'open'
                                          AND e.evidence LIKE 'fix_batch:%released (not fixed):%')
                         AS released_at,
                       (array_agg(substring(e.evidence FROM 'fix_batch:(\\d+)')
                                  ORDER BY e.at DESC)
                        FILTER (WHERE e.to_status = 'open'
                                AND e.evidence LIKE 'fix_batch:%released (not fixed):%'))[1]
                         AS released_batch_id,
                       (array_agg(e.evidence ORDER BY e.at DESC)
                        FILTER (WHERE e.to_status = 'open'
                                AND e.evidence LIKE 'fix_batch:%released (not fixed):%'))[1]
                         AS released_note
                FROM verification.issue_events e WHERE e.issue_id = i.issue_id
            ) h ON true
            WHERE i.error_type = :t AND i.status = ANY(:s) AND i.fix_batch_id IS NULL
              AND i.scope = :sc
              AND NOT {_PENDING_WITHDRAW_SQL} AND {'' if held else 'NOT '}{_HELD_SQL}
            ORDER BY i.issue_id"""), {"t": error_type, "s": list(statuses), "sc": scope}).mappings()]


# Inactive (delisted) corps never get reloaded by a fix batch (user decision 2026-12-26): their parsed rows are purged on
# purpose, and batches 331..496 wrote 200+ of those filings back. Kept out when targets are added AND at reload time,
# because a corp can become inactive in between.
_INACTIVE_FILING_SQL = """EXISTS (SELECT 1 FROM filings xf JOIN corporations xc ON xc.corp_code = xf.corp_code
                                   WHERE xf.rcept_no = {r} AND xc.is_active = FALSE)"""


def batch_new(error_type: str, title: str, issue_ids: list[int] | None,
              rule_id: str | None = None, scope: str = "report") -> dict:
    _require("fix")
    with _Tx(evidence=f"batch new: {title}") as conn:
        bid = conn.execute(text("""
            INSERT INTO verification.fix_batches (error_type, rule_id, title, scope)
            VALUES (:t, :r, :ti, :sc) RETURNING batch_id"""),
            {"t": error_type, "r": rule_id, "ti": title[:200], "sc": scope}).scalar_one()
        if issue_ids is None:
            issue_ids = [r[0] for r in conn.execute(text(f"""
                SELECT issue_id FROM verification.issues i
                WHERE error_type = :t AND status IN ('open', 'reopened') AND fix_batch_id IS NULL
                  AND i.scope = :sc
                  AND NOT {_PENDING_WITHDRAW_SQL} AND NOT {_HELD_SQL}"""),
                {"t": error_type, "sc": scope}).fetchall()]
        n = conn.execute(text("""
            UPDATE verification.issues SET fix_batch_id = :b, status = 'fixing',
                   -- freeze (1) is recognised by rule_id R162-e; a batch --rule must not erase it
                   rule_id = CASE WHEN error_type = 'sign_flip' AND rule_id = 'R162-e'
                                       AND created_at < TIMESTAMPTZ '2026-09-26 00:00:00+09'
                                  THEN rule_id ELSE coalesce(:r, rule_id) END
             WHERE issue_id = ANY(:ids) AND status IN ('open', 'reopened') AND scope = :sc"""),
            {"b": bid, "ids": issue_ids, "r": rule_id, "sc": scope}).rowcount
        conn.execute(text(f"""
            INSERT INTO verification.batch_targets (batch_id, rcept_no)
            SELECT DISTINCT :b, i.rcept_no FROM verification.issues i WHERE i.fix_batch_id = :b
              AND NOT {_INACTIVE_FILING_SQL.format(r='i.rcept_no')}
            ON CONFLICT DO NOTHING"""), {"b": bid})
    return {"batch_id": bid, "issues": n}


def batch_add_targets(batch_id: int, rcepts: list[str]) -> int:
    _require("fix")
    with _Tx() as conn:
        return conn.execute(text(f"""
            INSERT INTO verification.batch_targets (batch_id, rcept_no)
            SELECT :b, f.rcept_no FROM filings f WHERE f.rcept_no = ANY(:rs)
              AND NOT {_INACTIVE_FILING_SQL.format(r='f.rcept_no')}
            ON CONFLICT DO NOTHING"""), {"b": batch_id, "rs": rcepts}).rowcount


def batch_set(batch_id: int, *, status: str | None = None, rule_id: str | None = None,
              note: str | None = None, commit_sha: str | None = None) -> None:
    """★2026-09-30(사용자 지시) — batch #22(2026-09-26, "source_defect 180건 전수조사 —
    원문결함 확인, 코드수정 불필요")가 `status='done'`으로 닫혔는데 issue 183건이 여전히
    `fixing`에 남아있었다: 트리거가 `fixed`를 거부(재적재해도 데이터가 안 바뀜 = 오탐)했고,
    그렇다고 `--exclude`로 `fixing→open` 풀어주지도 않은 채 배치만 닫아버린 것 — 그 이후
    이 이슈들은 fix_batch_id가 이미 done인 배치를 계속 가리켜서 fix_queue 에도 안 보이고,
    fixed 도 open 도 아니라서 아무도 안 건드리는 상태로 영구 고아가 됐다(회귀:
    fin2/tests/test_verification_ops.py::test_batch_set_done_refuses_when_issues_still_fixing).
    done/abandoned 으로 닫기 전에 이 배치의 `fixing` 잔량을 막아 재발을 원천 차단한다 —
    코드수정이 필요없다고 판단됐으면 `batch mark-fixed <id> --exclude <남은 issue_id들>
    --note "사유"` 로 먼저 풀어줄 것. `--exclude` 로 풀린 issue 는 아직 배치가 열려있는
    동안은 다시 집을 수 있게 fix_batch_id 를 일부러 안 지운다(재수거 시나리오,
    test_fix_batch_cycle_and_recheck) — 그래서 배치를 진짜로 닫는 지금 이 시점에
    한 번만 정리한다."""
    if status in ("done", "abandoned"):
        with engine.connect() as conn:
            stuck = [r[0] for r in conn.execute(text("""
                SELECT issue_id FROM verification.issues
                WHERE fix_batch_id = :b AND status = 'fixing' ORDER BY issue_id"""),
                {"b": batch_id}).fetchall()]
        if stuck:
            raise VqError(
                f"batch {batch_id} 를 {status} 로 닫을 수 없다 — 이슈 {len(stuck)}건이 아직 "
                f"'fixing'이다(오탐이면 fixed 대신 --exclude 로 open 으로 풀 것): {stuck[:20]}"
                + (" ..." if len(stuck) > 20 else ""))
    with _Tx() as conn:
        conn.execute(text("""
            UPDATE verification.fix_batches
               SET status = coalesce(:s, status), rule_id = coalesce(:r, rule_id),
                   note = coalesce(:n, note), commit_sha = coalesce(:c, commit_sha),
                   updated_at = now(),
                   done_at = CASE WHEN :s IN ('done', 'abandoned') THEN now() ELSE done_at END
             WHERE batch_id = :b"""),
            {"b": batch_id, "s": status, "r": rule_id, "n": note, "c": commit_sha})
        if status in ("done", "abandoned"):
            # Batch is closing for good — an issue released via --exclude sits at `open`
            # with fix_batch_id still pointing here (deliberately, for the re-take window
            # above); once the batch is done nothing will ever write to that row again to
            # trigger the lazy auto-clear, so it stays invisible to fix_queue forever
            # (batch #22). `fixed`/`closed` issues are left alone — their fix_batch_id is a
            # wanted audit trail (test_reopen_after_batch_done_clears_stale_fix_batch_id
            # clears it lazily on its own next transition, by design).
            conn.execute(text("""
                UPDATE verification.issues SET fix_batch_id = NULL
                 WHERE fix_batch_id = :b AND status IN ('open', 'reopened')"""), {"b": batch_id})


def batch_info(batch_id: int) -> dict:
    """Status of one batch whatever its scope or state (fix_queue lists open batches of one scope)."""
    with engine.connect() as conn:
        b = conn.execute(text("""
            SELECT batch_id, scope, status, error_type, rule_id, title FROM verification.fix_batches
            WHERE batch_id = :b"""), {"b": batch_id}).mappings().fetchone()
        if b is None:
            raise VqError(f"batch {batch_id} 가 없다")
        targets = dict(conn.execute(text("""
            SELECT status, count(*) FROM verification.batch_targets WHERE batch_id = :b GROUP BY 1"""),
            {"b": batch_id}).fetchall())
        failed = [dict(r) for r in conn.execute(text("""
            SELECT last_error AS error, count(*) AS n, min(rcept_no) AS example
            FROM verification.batch_targets WHERE batch_id = :b AND status = 'failed'
            GROUP BY 1 ORDER BY 2 DESC LIMIT 10"""), {"b": batch_id}).mappings()]
    return {**dict(b), "targets": targets, "failed": failed}


def _git(*args: str) -> str:
    out = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True,
                         timeout=60)
    if out.returncode != 0:
        raise VqError(f"git {' '.join(args)} 실패: {out.stderr.strip()}")
    return out.stdout.strip()


def require_clean_pushed_head() -> str:
    """Reloads must be reproducible from a commit that is already on origin/main."""
    commit = parser_commit()
    if commit.endswith("-dirty") or commit == "unknown":
        raise VqError(f"작업트리에 미커밋 변경이 있다({commit}) — 커밋·push 후 재적재할 것.")
    _git("fetch", "-q", "origin", "main")
    ok = subprocess.run(["git", "-C", str(REPO_ROOT), "merge-base", "--is-ancestor", "HEAD",
                         "origin/main"], capture_output=True).returncode == 0
    if not ok:
        raise VqError("HEAD 가 origin/main 에 없다 — `git push origin HEAD:main` 후 재적재할 것"
                      "(검증 러너가 같은 코드를 받아야 한다).")
    # 2026-10-10: a worktree left on an old commit (e.g. before R0-2) passed the check above
    # and would reload layer 2 with the old parser — the HEAD must also contain origin/main.
    current = subprocess.run(["git", "-C", str(REPO_ROOT), "merge-base", "--is-ancestor", "origin/main",
                              "HEAD"], capture_output=True).returncode == 0
    if not current:
        raise VqError("HEAD 가 origin/main 보다 뒤처졌다 — `git merge --ff-only origin/main` 후 재적재할 것"
                      "(옛 파서로 계층2 를 다시 쓰지 않도록).")
    return commit


# raw_report 심링크(= NAS, `/Volumes/tj_finance_data`)는 SMB 라 대량 재적재에서
# 병목이다(메모리 `feedback-bulk-read-use-sdcard`: 8샤드로도 3.5시간에 13%). 로컬
# SD카드 미러(`/Volumes/dart_data/raw_report`)가 있으면 그리로 치환해서 읽는다 —
# 이미 여러 일회성 backfill 스크립트가 쓰던 패턴(예: `scripts/backfill_r164_sce_appropriation_guard.py`)
# 을 배치-추적 재적재(`vq.py batch reload`)에도 R162-d(2026-09-25)에서 옮겨왔다.
_RAW_REPORT_NAS = "/Users/taejin/Project/tj_finance/raw_report"
_RAW_REPORT_SD = "/Volumes/dart_data/raw_report"


def _sd_path(file_path: str) -> str:
    """NAS 경로를 SD 미러 경로로 치환한다 — 그 파일이 SD 에 실제로 있을 때만."""
    if not file_path.startswith(_RAW_REPORT_NAS):
        return file_path
    candidate = _RAW_REPORT_SD + file_path[len(_RAW_REPORT_NAS):]
    if Path(candidate).exists():
        return candidate
    from collector.raw_paths import on_disk
    return str(on_disk(file_path))   # NFC path vs NFD folder on the NAS (2026-11-17)


def _reload_rcept(rcept: str, reason: str, use_sd: bool = False) -> tuple[str, str | None]:
    """Re-extract one filing from its XML (or, R170, its XBRL instance zip) and store
    body(+notes)+table meta in ONE transaction (same routines as the daily
    collector/note_lines_sync.py / collector/xbrl_instance_lines_sync.py)."""
    from psycopg2 import errors as pg_errors
    from sqlalchemy.exc import DBAPIError

    from collector.db import get_session
    from fin2.extract.layer3_corrections import (extract_xbrl_with_corrections,
                                                 extract_xml_with_corrections,
                                                 store_layer3_corrections)
    from fin2.extract.report_lines import store_note_lines, store_report_lines, store_report_tables

    with get_session() as s:
        # 2026-10-10 (docs/plans/viewer_xml_source_policy_2026-10-10.md): no completed main XML
        # but a web-viewer print -> that XML is the source (as the daily ④-4 loads it)
        t = s.execute(text("""
            SELECT CASE WHEN dt.status = 'completed' AND dt.file_type = 'xml' THEN dt.file_path
                        WHEN dt.viewer_xml_path IS NOT NULL THEN dt.viewer_xml_path
                        ELSE dt.file_path END AS file_path,
                   CASE WHEN dt.status = 'completed' AND dt.file_type = 'xml' THEN 'xml'
                        WHEN dt.viewer_xml_path IS NOT NULL THEN 'xml'
                        ELSE dt.file_type END AS file_type,
                   f.corp_code, f.fiscal_year, f.fiscal_period, f.period_end_date
            FROM download_tasks dt JOIN filings f USING (rcept_no)
            WHERE dt.rcept_no = :r
              AND ((dt.status = 'completed' AND dt.file_type IN ('xml', 'xbrl_zip')
                    AND dt.file_path IS NOT NULL)
                   OR dt.viewer_xml_path IS NOT NULL)
            LIMIT 1"""), {"r": rcept}).fetchone()
    if t is None:
        return "failed", "XML/XBRL 원문 없음 — PDF 경로는 전용 스크립트로 처리"
    from collector.raw_paths import on_disk_str
    from fin2.verification.source_files import require_store
    file_path = _sd_path(t.file_path) if use_sd and t.file_type == "xml" else on_disk_str(t.file_path)
    if not Path(file_path).exists():
        require_store(t.file_path)       # storage down -> SourceUnavailable (OSError): batch_reload defers it
        return "failed", "XML/XBRL 원문 없음 — PDF 경로는 전용 스크립트로 처리"
    if t.file_type == "xbrl_zip":
        # R170: XBRL-instance filings (body only, no notes) — the same extract+store
        # the daily collector/xbrl_instance_lines_sync.py does.
        lines, corrections = extract_xbrl_with_corrections(
            t.file_path, rcept_no=rcept, corp_code=t.corp_code, report_fiscal_year=t.fiscal_year,
            report_fiscal_period=t.fiscal_period, period_end_date=t.period_end_date)
    else:
        from fin2.extract.sce_dated_anchors import load_prior_evidence
        with get_session() as s:
            prior_bs, prior_is = load_prior_evidence(s, t.corp_code, rcept)  # R187 / R189-b
        lines, corrections = extract_xml_with_corrections(
            file_path, rcept_no=rcept, corp_code=t.corp_code, report_fiscal_year=t.fiscal_year,
            report_fiscal_period=t.fiscal_period, include_notes=True,
            prior_balances=prior_bs, prior_income=prior_is)
    if not lines:
        return "failed", "추출 0행 — 기존 적재를 지우지 않고 중단"
    try:
        with get_session() as s:
            s.execute(text("SELECT set_config('verification.load_reason', :r, true)"),
                      {"r": reason})
            if t.file_type == "xml":
                _keep_attachment_bases(s, rcept, lines)              # R489
                store_note_lines(s, rcept, lines)
            # R219: the XML path rewrites note_lines too, so its table meta is rewritten in
            # full; the XBRL path is body-only and must keep the XML-derived note meta.
            store_report_tables(s, rcept, lines,
                                scope="all" if t.file_type == "xml" else "body")
            if t.file_type == "xml":
                _reload_attachment_notes(s, rcept, t.file_path)      # R489
            store_report_lines(s, rcept, lines)
            store_layer3_corrections(s, rcept, corrections)   # R0-2: after the printed rows
            from collector.xbrl_instance_lines_sync import store_filing_evidences
            store_filing_evidences(s, rcept, file_path, xml_source=t.file_type == "xml")
            cleared = s.execute(text("UPDATE download_tasks SET layer2_reload_pending = FALSE "
                                     "WHERE rcept_no = :r AND layer2_reload_pending"),
                                {"r": rcept}).rowcount
            if cleared and t.file_type == "xml" and not t.file_path.endswith(".viewer.xml"):
                # R356: now read from the main XML, not the viewer print — the daily post
                # stages (⑤) must run again on it (collector/note_lines_sync.py, same rule)
                s.execute(text("DELETE FROM pipeline_post_stage_done WHERE rcept_no = :r"),
                          {"r": rcept})
    except DBAPIError as exc:
        if isinstance(exc.orig, pg_errors.LockNotAvailable):
            return "deferred", "검증 중(lease) — lease 종료 후 재시도"
        return "failed", f"{type(exc.orig).__name__}: {str(exc.orig)[:300]}"
    except (ValueError, _AttachmentReloadError) as exc:            # manual-row guard / R489
        return "failed", str(exc)[:300]
    return "done", None


# R468: a body that sends all its notes to an attached report legitimately extracts zero note rows.
_R468_DROP_BODY_NOTES_WHEN_ATTACHED = True


def _body_notes_are_attached(rcept: str, file_path: str) -> bool:
    """R468: may a zero-row note extraction replace the loaded body note rows?

    Both must hold: the body prints a sentence sending the notes as a whole (not only the consolidated ones) to an
    attached report, and the attachment's note rows are already loaded. Otherwise zero rows is treated as a reading
    failure and the loaded rows are kept."""
    if not _R468_DROP_BODY_NOTES_WHEN_ATTACHED:
        return False
    from collector.attached_report import body_attached_refs
    from collector.db import get_session

    if not any(ref.basis_hint != "consolidated" for ref in body_attached_refs(file_path)):      # None or 'both' (R487)
        return False
    with get_session() as s:
        return s.execute(text("SELECT 1 FROM note_lines WHERE rcept_no = :r AND source_doc IS NOT NULL LIMIT 1"),
                         {"r": rcept}).first() is not None


# R498: R491 stops reading the report's own "other matters" block as notes; a filing with nothing else then has zero note
# rows on purpose, and the zero-row guard would keep exactly the rows R491 is meant to remove.
_R498_DROP_OTHER_MATTERS_ROWS = True


def _zero_rows_by_r491(extract) -> bool:
    """R498: is R491 (or R523, which drops the tables behind a line that only refers to the attached report) the only reason
    this extraction has no note rows?

    `extract()` re-reads the same document. With these rules off it must find note tables again: then the document was read
    well and the rules alone removed them. Still zero = something else went wrong, and the loaded rows are kept."""
    from fin2.extract import legacy_notes

    if not (_R498_DROP_OTHER_MATTERS_ROWS and legacy_notes._R491_OTHER_MATTERS_BLOCK):
        return False
    switches = ("_R491_OTHER_MATTERS_BLOCK", "_R523_REFERENCE_IS_NO_MARKER", "_R523B_DEBT_FORM_TABLES")
    saved = {name: getattr(legacy_notes, name) for name in switches}
    for name in switches:
        setattr(legacy_notes, name, False)
    try:
        return any(l.statement == "note" for l in extract())
    finally:
        for name, value in saved.items():
            setattr(legacy_notes, name, value)


# R516: until R434 a sentence like '※ 재무제표에 대한 주석은 첨부된 검토보고서를 참조하시기 바랍니다' opened a note zone, so the
# report's own 'other matters' tables behind it (bad debt, inventory, debt securities) were loaded as notes.
_R516_DROP_ROWS_OF_REFERRED_NOTES = True


def _notes_only_referred(file_path: str) -> bool:
    """R516: may a zero-row extraction replace the loaded body rows because the document prints no notes at all?

    True only when the statement section sends the reader elsewhere for the notes and prints neither a note marker nor a
    note heading. The attachment need not be loaded (unlike R468): the rows are no notes either way."""
    if not _R516_DROP_ROWS_OF_REFERRED_NOTES:
        return False
    from fin2.extract.legacy_notes import notes_only_referred
    from parser.xml.dart_xml_parser import _parse_xml_file
    from parser.xml.section_detector import assign_note_tables_with_titles

    root = _parse_xml_file(Path(file_path))
    return root is not None and not assign_note_tables_with_titles(root) and notes_only_referred(root)


# R489: a reload also re-reads the saved attachment notes (note_lines.source_doc); before, only the body rows were rewritten
# and the attachment rows stayed as the parser of their first load had read them.
_R489_RELOAD_ATTACHMENT_NOTES = True


class _AttachmentReloadError(Exception):
    """The loaded attachment rows would be lost without a replacement: the whole filing is rolled back."""


def _keep_attachment_bases(session, rcept: str, lines) -> None:
    """R489: call before the body rows are stored. Storing body notes of a basis deletes the attachment rows of that basis
    (R435). When the attachment is what carries the basis now, a body that suddenly yields it has so far been a misreading
    (statement tables read as notes, 20141229000301: 84 rows against 930 real ones), so the filing is stopped instead."""
    if not _R489_RELOAD_ATTACHMENT_NOTES:
        return
    new = {l.basis for l in lines if l.statement == "note"}
    if not new:
        return
    taken = new & {r[0] for r in session.execute(text(
        "SELECT DISTINCT basis FROM note_lines WHERE rcept_no = :r AND source_doc IS NOT NULL"), {"r": rcept})}
    if taken:
        raise _AttachmentReloadError(f"본문이 첨부에 실린 기준 {sorted(map(str, taken))} 의 주석 행을 새로 냄 — 첨부 행이 지워지므로 확인 전에는 중단")


def _only_attachment_notes(rcept: str) -> bool:
    """R489: the filing has attachment note rows and no body note rows, so a zero-row body extraction loses nothing."""
    if not _R489_RELOAD_ATTACHMENT_NOTES:
        return False
    from collector.db import get_session

    with get_session() as s:
        docs = {r[0] for r in s.execute(text("SELECT DISTINCT source_doc FROM note_lines WHERE rcept_no = :r"), {"r": rcept})}
    return bool(docs) and None not in docs


def _reload_attachment_notes(session, rcept: str, file_path: str) -> None:
    """R489: re-read the attachment notes of a filing that has some loaded, in the caller's transaction and after its body
    rows. `file_path` = the body document on the primary storage (the attachments sit next to it). The database is asked
    first: a stat on the NAS for each of the many filings without attachments would be slow."""
    if not _R489_RELOAD_ATTACHMENT_NOTES:
        return
    loaded = {r[0] for r in session.execute(text(
        "SELECT DISTINCT source_doc FROM note_lines WHERE rcept_no = :r AND source_doc IS NOT NULL"), {"r": rcept})}
    if not loaded:
        return
    from collector.attached_report import load_attachment_notes
    from collector.raw_paths import on_disk_str
    from fin2.verification.source_files import require_store

    res = load_attachment_notes(session, rcept, Path(on_disk_str(file_path)).parent)
    unread = {i: res["skipped"].get(i, "not_in_manifest") for i in loaded if i not in res["loaded"]
              and res["skipped"].get(i) != "body_has_basis"}
    if unread:
        require_store(file_path)         # storage down -> SourceUnavailable (OSError): batch_reload defers it
        raise _AttachmentReloadError(f"첨부 주석을 다시 읽지 못함 {unread} — 기존 적재를 지우지 않고 중단")


def _reload_note(rcept: str, reason: str, use_sd: bool = False) -> tuple[str, str | None]:
    """Re-extract one filing and rewrite ONLY its notes (note_lines + the note part of
    report_tables). The statements (report_lines, layer3 corrections) are left alone: a note fix
    must not change - and so must not demote - the statement slots the report_lines campaign has
    already verified (a full `_reload_rcept` of 200 note-batch filings rewrote the income statement
    of 136 of them because the stored `section_path` predated the 주당손익 -> 주당이익 label change
    and sent 136 passed report slots back to pending, 2026-10-28). XBRL-only filings have no notes."""
    from psycopg2 import errors as pg_errors
    from sqlalchemy.exc import DBAPIError

    from collector.db import get_session
    from fin2.extract.layer3_corrections import extract_xml_with_corrections
    from fin2.extract.report_lines import store_note_lines, store_report_tables

    with get_session() as s:
        t = s.execute(text("""
            SELECT CASE WHEN dt.status = 'completed' AND dt.file_type = 'xml' THEN dt.file_path
                        ELSE dt.viewer_xml_path END AS file_path,
                   f.corp_code, f.fiscal_year, f.fiscal_period
            FROM download_tasks dt JOIN filings f USING (rcept_no)
            WHERE dt.rcept_no = :r
              AND ((dt.status = 'completed' AND dt.file_type = 'xml' AND dt.file_path IS NOT NULL)
                   OR dt.viewer_xml_path IS NOT NULL)
            LIMIT 1"""), {"r": rcept}).fetchone()
    if t is None or not t.file_path:
        return "failed", "XML 원문 없음 — 주석은 XML/웹뷰 인쇄본에서만 읽는다"
    from collector.raw_paths import on_disk_str
    from fin2.verification.source_files import require_store
    file_path = _sd_path(t.file_path) if use_sd else on_disk_str(t.file_path)
    if not Path(file_path).exists():
        require_store(t.file_path)       # storage down -> SourceUnavailable (OSError): batch_reload defers it
        return "failed", "XML 원문 없음 — 주석은 XML/웹뷰 인쇄본에서만 읽는다"
    def _extract():
        return extract_xml_with_corrections(
            file_path, rcept_no=rcept, corp_code=t.corp_code, report_fiscal_year=t.fiscal_year,
            report_fiscal_period=t.fiscal_period, include_notes=True)[0]

    lines = _extract()
    if (not any(l.statement == "note" for l in lines) and not _only_attachment_notes(rcept)
            and not _body_notes_are_attached(rcept, file_path) and not _zero_rows_by_r491(_extract)
            and not _notes_only_referred(file_path)):
        return "failed", "주석 추출 0행 — 기존 적재를 지우지 않고 중단"
    try:
        with get_session() as s:
            s.execute(text("SELECT set_config('verification.load_reason', :r, true)"),
                      {"r": reason})
            _keep_attachment_bases(s, rcept, lines)
            store_note_lines(s, rcept, lines)
            store_report_tables(s, rcept, lines, scope="note")
            _reload_attachment_notes(s, rcept, t.file_path)
    except DBAPIError as exc:
        if isinstance(exc.orig, pg_errors.LockNotAvailable):
            return "deferred", "검증 중(lease) — lease 종료 후 재시도"
        return "failed", f"{type(exc.orig).__name__}: {str(exc.orig)[:300]}"
    except _AttachmentReloadError as exc:
        return "failed", str(exc)[:300]
    return "done", None


def _reload_biz(rcept: str, reason: str, use_sd: bool = False) -> tuple[str, str | None]:
    """Layer 2 of the '사업의 내용' tables for one filing (biz_section_tables, all four domains)
    followed by the layer-3 rebuild of that fiscal year (biz_metrics, order_backlog) - the same
    two steps the daily pipeline runs (collector/biz_metrics.py ensure_biz_raw_tables +
    sync_biz_metrics_corp). Layer 3 must follow: a fix batch that stopped after layer 2 once left
    derived rows stale for weeks (see memory r211-r212)."""
    from psycopg2 import errors as pg_errors
    from sqlalchemy.exc import DBAPIError

    from collector.biz_metrics import sync_biz_metrics_corp
    from collector.biz_metrics_periodic import (sync_biz_metrics_periodic_corp,
                                                sync_order_backlog_periodic_corp)
    from collector.db import get_session
    from collector.order_backlog import sync_order_backlog_corp
    from fin2.layer2.biz_raw_tables import extract_biz_raw_tables, store_biz_raw_tables

    with get_session() as s:
        t = s.execute(text("""
            SELECT CASE WHEN dt.status = 'completed' AND dt.file_type = 'xml' THEN dt.file_path
                        ELSE dt.viewer_xml_path END AS file_path,
                   f.corp_code, f.fiscal_year, f.report_type
            FROM download_tasks dt JOIN filings f USING (rcept_no)
            WHERE dt.rcept_no = :r
              AND ((dt.status = 'completed' AND dt.file_type = 'xml' AND dt.file_path IS NOT NULL)
                   OR dt.viewer_xml_path IS NOT NULL)
            LIMIT 1"""), {"r": rcept}).fetchone()
    if t is None or not t.file_path:
        return "failed", "XML 원문 없음 — PDF 경로는 전용 스크립트로 처리"
    from collector.raw_paths import on_disk_str
    from fin2.verification.source_files import require_store
    file_path = _sd_path(t.file_path) if use_sd else on_disk_str(t.file_path)
    if not Path(file_path).exists():
        require_store(t.file_path)       # storage down -> SourceUnavailable (OSError): batch_reload defers it
        return "failed", "XML 원문 없음 — PDF 경로는 전용 스크립트로 처리"
    rows = extract_biz_raw_tables(Path(file_path), t.corp_code, t.fiscal_year, t.report_type)
    if not rows:
        return "failed", "추출 0표 — 기존 적재를 지우지 않고 중단"
    try:
        with get_session() as s:
            s.execute(text("SELECT set_config('verification.load_reason', :r, true)"),
                      {"r": reason})
            store_biz_raw_tables(s, rcept, rows)
            if t.report_type == "annual":
                sync_biz_metrics_corp(s, t.corp_code, t.fiscal_year)
                sync_order_backlog_corp(s, t.corp_code, t.fiscal_year)
            else:       # quarter / half: R289 periodic tables, one (corp, year, period) at a time
                sync_biz_metrics_periodic_corp(s, t.corp_code, t.fiscal_year)
                sync_order_backlog_periodic_corp(s, t.corp_code, t.fiscal_year)
    except DBAPIError as exc:
        if isinstance(exc.orig, pg_errors.LockNotAvailable):
            return "deferred", "검증 중(lease) — lease 종료 후 재시도"
        return "failed", f"{type(exc.orig).__name__}: {str(exc.orig)[:300]}"
    return "done", None


def batch_reload(batch_id: int, limit: int | None = None,
                 shard: tuple[int, int] | None = None, use_sd: bool = False) -> dict:
    """`shard=(i, n)` reloads only targets with int(rcept) % n == i, so n processes can
    share one batch without touching the same filing. `use_sd` reads XML from the local
    SD-card mirror (`/Volumes/dart_data/raw_report`) instead of the NAS symlink when the
    file exists there — lets one shard hit SD while another hits NAS concurrently
    (R162-d 2026-09-25; NAS-only sharding bottlenecked on SMB, see PARSING_RULES.md)."""
    _require("fix")
    commit = require_clean_pushed_head()
    batch_set(batch_id, status="reloading", commit_sha=commit)
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT t.rcept_no, {_INACTIVE_FILING_SQL.format(r='t.rcept_no')} AS inactive
            FROM verification.batch_targets t
            WHERE t.batch_id = :b AND t.status IN ('pending', 'deferred') ORDER BY t.rcept_no"""),
            {"b": batch_id}).fetchall()
    targets = [r.rcept_no for r in rows if not r.inactive]
    skipped = [r.rcept_no for r in rows if r.inactive]
    if skipped:
        with _Tx() as conn:
            conn.execute(text("""
                UPDATE verification.batch_targets SET status = 'failed', updated_at = now(),
                       last_error = 'inactive corp: not reloaded (2026-12-26)'
                 WHERE batch_id = :b AND rcept_no = ANY(:r) AND status IN ('pending', 'deferred')"""),
                {"b": batch_id, "r": skipped})
    with engine.connect() as conn:
        bscope = conn.execute(text("SELECT scope FROM verification.fix_batches WHERE batch_id = :b"),
                              {"b": batch_id}).scalar_one()
        corp_of = {}
        if shard and bscope == "biz":
            corp_of = dict(conn.execute(text(
                "SELECT rcept_no, corp_code FROM filings WHERE rcept_no = ANY(:r)"),
                {"r": targets}).fetchall())
    if shard:
        # biz: the layer-3 rebuild deletes and re-inserts a whole (corp, fiscal_year); two shards
        # doing that for filings of one company would interleave and duplicate rows -> shard by corp
        key = (lambda t: int(corp_of[t])) if bscope == "biz" else int
        targets = [t for t in targets if key(t) % shard[1] == shard[0]]
    if limit:
        targets = targets[:limit]
    reload_fn = {"report": _reload_rcept, "note": _reload_note, "biz": _reload_biz}[bscope]
    tally = {"done": 0, "deferred": 0, "failed": 0}
    io_streak = 0
    for i, rcept in enumerate(targets, 1):
        status, err, io_err = None, None, None
        for sd in ([True, False] if use_sd else [False]):     # SD read failed -> try the NAS path once
            try:
                status, err = reload_fn(rcept, f"fix_batch:{batch_id}", use_sd=sd)
                io_err = None
                break
            except OSError as exc:
                io_err = exc
        if io_err is not None:
            # A volume (NAS / SD card) dropped mid-run: 2026-12-21 one FileNotFoundError killed batch 421
            # at 46,700 filings. Defer this filing (retried next reload); stop when it keeps happening.
            status, err = "deferred", f"원문 읽기 실패({type(io_err).__name__}) — 다음 reload 때 재시도"
            io_streak += 1
        else:
            io_streak = 0
        tally[status] += 1
        with _Tx() as conn:
            conn.execute(text("""
                UPDATE verification.batch_targets SET status = :s, attempts = attempts + 1,
                       last_error = :e, updated_at = now()
                 WHERE batch_id = :b AND rcept_no = :r"""),
                {"s": status, "e": err, "b": batch_id, "r": rcept})
        if io_streak >= 20:
            raise VqError("원문 읽기 오류가 20건 연속 — 저장소(NAS/SD) 연결을 확인한 뒤 다시 reload 한다")
        if i % 50 == 0:
            print(f"  [{i}/{len(targets)}] {tally}", flush=True)
    return {"batch_id": batch_id, "commit": commit, "targets": len(targets),
            "skipped_inactive": len(skipped), **tally}


def batch_mark_fixed(batch_id: int, exclude: list[int] | None = None,
                     exclude_note: str | None = None, verdict: str | None = None,
                     release_only: bool = False) -> dict:
    """fixing → fixed for every issue of the batch whose filing was actually reloaded with
    changed data (the trigger enforces it). The rest stay fixing and are listed.

    The trigger checks that the FILING was reloaded, not that this issue's cell changed —
    an issue parked without a code fix (e.g. a source defect) whose filing got reloaded as
    a batch target would pass. `exclude` releases such issues fixing → open instead
    (batch #25: four parked issues were marked fixed this way).

    `verdict` says what the release means (see RELEASE_VERDICTS): `no_fix` = the DB is right now
    (verify withdraws it automatically), `defer` = the DB is wrong or the call is postponed (held
    out of fix-queue / `batch new`, listed by `issues --held`).

    `release_only` releases the excluded issues and leaves every other `fixing` issue alone, so
    a batch with both verdicts is handled as: release-only call for one verdict, then the normal
    call for the other (a plain call would mark the rest fixed on the first verdict)."""
    _require("fix")
    if exclude and verdict not in RELEASE_VERDICTS:
        raise VqError("--exclude 에는 --verdict no_fix|defer 가 필요하다 — no_fix=지금 DB 가 정답"
                      "(verify 가 자동 withdraw), defer=DB 가 틀렸거나 판단 보류(보류 목록으로)")
    if verdict and not exclude:
        # #109 incident: --verdict without --exclude marked the whole batch fixed
        raise VqError("--verdict 는 --exclude <issue_id,...> 와 함께만 쓴다(없으면 배치 전체가 fixed 로 간다)")
    if release_only and not exclude:
        raise VqError("--release-only 는 --exclude 와 함께만 쓴다")
    tag = {"no_fix": NO_FIX_TAG, "defer": DEFER_TAG}.get(verdict or "", "")
    commit = None if release_only else require_clean_pushed_head()
    fixed, not_changed, released = [], [], []
    with engine.connect() as conn:
        ids = [r[0] for r in conn.execute(text("""
            SELECT issue_id FROM verification.issues
            WHERE fix_batch_id = :b AND status = 'fixing' ORDER BY issue_id"""),
            {"b": batch_id}).fetchall()]
    excluded = set(exclude or ())
    stray = sorted(excluded - set(ids))
    if stray:
        # a typo here used to be ignored silently and the intended issue went fixed
        raise VqError(f"--exclude 의 {stray} 는 배치 #{batch_id} 의 fixing 이슈가 아니다 — 아무것도 바꾸지 않았다")
    for iid in [i for i in ids if i in excluded]:
        # fix_batch_id deliberately stays set here (not nulled) — a still-open batch may
        # legitimately re-take a released issue back into `fixing` (test_fix_batch_cycle_
        # and_recheck). It gets cleared once the batch itself closes (see batch_set()).
        with _Tx(evidence=f"fix_batch:{batch_id} released (not fixed): "
                          f"{(tag + ' ') if tag else ''}{exclude_note or ''}") as conn:
            conn.execute(text("""
                UPDATE verification.issues SET status = 'open' WHERE issue_id = :i"""), {"i": iid})
        released.append(iid)
    if release_only:
        return {"batch_id": batch_id, "fixed": [], "not_fixed": [], "released": released,
                "still_fixing": [i for i in ids if i not in excluded]}
    ids = [i for i in ids if i not in excluded]
    for iid in ids:
        try:
            with _Tx(evidence=f"fix_batch:{batch_id} @ {commit}") as conn:
                conn.execute(text("""
                    UPDATE verification.issues SET status = 'fixed', fixed_parser_commit = :c
                     WHERE issue_id = :i"""), {"c": commit, "i": iid})
            fixed.append(iid)
        except Exception as exc:  # noqa: BLE001 — trigger refusal is per issue
            not_changed.append((iid, str(getattr(exc, "orig", exc)).splitlines()[0][:200]))
    return {"batch_id": batch_id, "fixed": fixed, "not_fixed": not_changed, "released": released}


# ═══════════════════════ fix verdict → verify (withdraw) ═══════════════════════
def withdraw_released(dry_run: bool = False, ids: list[int] | None = None) -> dict:
    """Verify side of a fix `no_fix` release: withdraw (open → closed) every issue the fix side
    released with `--verdict no_fix`, carrying its conclusion into the closing evidence (which
    add_issues() then uses to refuse re-registering the cell). `ids` additionally takes those
    untagged releases made before --verdict existed that were no-fix conclusions. No model is
    involved — the verify runner calls this between runs.

    A filing whose only remaining issues were withdrawn here goes back to `pending` (via
    refresh_slot) and would cost a model run that just re-finds the same source defect. If it
    was not reloaded since those issues were registered (load_seq == the newest
    found_load_seq of its issues — i.e. the content the reviewer fully compared), it is passed
    directly instead. Slots that are claimed right now are left to their owner."""
    _require("verify")
    cond = (f"({_PENDING_WITHDRAW_SQL} OR (i.issue_id = ANY(:ids) AND {_UNTAGGED_RELEASE_SQL}))")
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(f"""
            SELECT i.issue_id, i.scope, i.rcept_no, i.corp_code, i.fiscal_year, i.fiscal_period,
                   i.error_type,
                   (SELECT e.evidence FROM verification.issue_events e
                     WHERE e.issue_id = i.issue_id AND e.action = 'transition'
                     ORDER BY e.at DESC, e.event_id DESC LIMIT 1) AS release_evidence
            FROM verification.issues i
            WHERE i.status = 'open' AND {cond}
            ORDER BY i.issue_id"""), {"ids": list(ids or [])}).mappings()]
    missing = sorted(set(ids or ()) - {r["issue_id"] for r in rows})
    if missing:
        raise VqError(f"--ids 중 태그 없는 반려(open) 이슈가 아닌 것: {missing}")
    out = {"withdrawn": [], "passed_filings": [], "dry_run": dry_run}
    if dry_run:
        out["withdrawn"] = [(r["issue_id"], r["rcept_no"], (r["release_evidence"] or "")[:160])
                            for r in rows]
        return out
    for r in rows:
        ev = r["release_evidence"] or ""
        ev = ev.replace(f"released (not fixed): {NO_FIX_TAG} ", "released (not fixed): ", 1)
        transition(r["issue_id"], "closed", f"{WITHDRAWN_NO_FIX_PREFIX} {ev}"[:2000])
        out["withdrawn"].append(r["issue_id"])
    # report filings keep their plain rcept_no in passed_filings (existing callers and tests);
    # note/biz filings are reported as "<scope>:<rcept_no>" because the same filing can be
    # pending in several scopes at once.
    for scope, rcept in sorted({(r["scope"], r["rcept_no"]) for r in rows}):
        if scope == "report":
            passed = _pass_after_withdraw(rcept)
        else:
            passed = _pass_after_withdraw_scope(scope, rcept)
        if passed:
            out["passed_filings"].append(rcept if scope == "report" else f"{scope}:{rcept}")
    return out


def _pass_after_withdraw_scope(scope: str, rcept: str) -> bool:
    """note/biz counterpart of _pass_after_withdraw: same rule, but the filing and slot state
    live in scope_progress_filings / scope_progress and the load in scope_loads."""
    with _Tx(evidence=f"withdraw-released[{scope}]: 남은 이슈가 모두 no_fix 결론으로 닫힘, "
                       "이슈 등록 이후 재적재 없음 → 등록 시 전체대조 결과로 pass") as conn:
        f = conn.execute(text("""
            SELECT pf.status, pf.corp_code, pf.fiscal_year, pf.fiscal_period,
                   sl.load_seq, p.status AS slot_status,
                   (SELECT count(*) FROM verification.issues i
                     WHERE i.scope = :sc AND i.rcept_no = pf.rcept_no
                       AND i.status <> 'closed') AS n_open,
                   (SELECT max(i.found_load_seq) FROM verification.issues i
                     WHERE i.scope = :sc AND i.rcept_no = pf.rcept_no) AS found_seq
            FROM verification.scope_progress_filings pf
            JOIN verification.scope_progress p
              ON p.scope = pf.scope AND p.corp_code = pf.corp_code
             AND p.fiscal_year = pf.fiscal_year AND p.fiscal_period = pf.fiscal_period
            LEFT JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
            WHERE pf.scope = :sc AND pf.rcept_no = :r FOR UPDATE OF pf"""),
            {"sc": scope, "r": rcept}).mappings().fetchone()
        if (f is None or f["status"] != "pending" or f["n_open"] or f["slot_status"] == "in_progress"
                or f["load_seq"] is None or f["load_seq"] != f["found_seq"]):
            return False
        conn.execute(text("""
            UPDATE verification.scope_progress_filings
               SET status = 'passed', verified_load_seq = :s, verified_scopes = NULL,
                   verified_at = now(), verified_by = verification.actor(),
                   note = :n, updated_at = now()
             WHERE scope = :sc AND rcept_no = :r"""),
            {"s": f["load_seq"], "sc": scope, "r": rcept,
             "n": f"[withdraw-released][{scope}] 미해결 이슈가 모두 수정쪽 no_fix 결론(원문결함·오탐)으로 "
                  "withdraw 됨 — 등록 시점 전체대조 결과로 pass"})
        conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                     {"sc": scope, "c": f["corp_code"], "y": f["fiscal_year"], "p": f["fiscal_period"]})
    return True


def _pass_after_withdraw(rcept: str) -> bool:
    with _Tx(evidence="withdraw-released: 남은 이슈가 모두 no_fix 결론으로 닫힘, "
                      "이슈 등록 이후 재적재 없음 → 등록 시 전체대조 결과로 pass") as conn:
        f = conn.execute(text("""
            SELECT pf.status, pf.corp_code, pf.fiscal_year, pf.fiscal_period,
                   fl.load_seq, fl.scope_hashes, p.status AS slot_status,
                   (SELECT count(*) FROM verification.issues i
                     WHERE i.rcept_no = pf.rcept_no AND i.scope = 'report'
                       AND i.status <> 'closed') AS n_open,
                   (SELECT max(i.found_load_seq) FROM verification.issues i
                     WHERE i.rcept_no = pf.rcept_no AND i.scope = 'report') AS found_seq
            FROM verification.progress_filings pf
            JOIN verification.progress p USING (corp_code, fiscal_year, fiscal_period)
            LEFT JOIN verification.filing_loads fl USING (rcept_no)
            WHERE pf.rcept_no = :r FOR UPDATE OF pf"""), {"r": rcept}).mappings().fetchone()
        if (f is None or f["status"] != "pending" or f["n_open"] or f["slot_status"] == "in_progress"
                or not f["scope_hashes"] or f["load_seq"] is None or f["load_seq"] != f["found_seq"]):
            return False
        conn.execute(text("""
            UPDATE verification.progress_filings
               SET status = 'passed', verified_load_seq = :s, verified_scopes = CAST(:sc AS text[]),
                   verified_scope_hashes = CAST(:h AS jsonb), verified_at = now(),
                   verified_by = verification.actor(), note = :n, updated_at = now()
             WHERE rcept_no = :r"""),
            {"r": rcept, "s": f["load_seq"], "sc": sorted(f["scope_hashes"]),
             "h": json.dumps(f["scope_hashes"]),
             "n": "[withdraw-released] 미해결 이슈가 모두 수정쪽 no_fix 결론(원문결함·오탐)으로 "
                  "withdraw 됨 — 등록 시점 전체대조 결과로 pass"})
        conn.execute(text("SELECT verification.refresh_slot(:c, :y, :p)"),
                     {"c": f["corp_code"], "y": f["fiscal_year"], "p": f["fiscal_period"]})
    return True


# ═══════════════════════════════ status ═══════════════════════════════
def machine_status(conn) -> dict:
    rows = conn.execute(text("""
        SELECT mc.verdict, mc.audit, (mc.load_seq IS NOT DISTINCT FROM fl.load_seq) AS cur,
               count(*) AS n
        FROM verification.machine_checks mc
        LEFT JOIN verification.filing_loads fl USING (rcept_no)
        GROUP BY 1, 2, 3""")).fetchall()
    out: dict = {"current": {}, "stale": 0, "audit": 0}
    for verdict, audit, cur, n in rows:
        if not cur:
            out["stale"] += n
            continue
        out["current"][verdict] = out["current"].get(verdict, 0) + n
        if audit:
            out["audit"] += n
    out["gate"] = "on" if machine_gate_on(conn) else "off"
    out["model_ready_slots"] = model_ready_slots(conn)
    from fin2.verification import scope_review
    out["scope_model_ready_slots"] = {sc: scope_review.model_ready_slots(conn, sc)
                                      for sc in scope_review.SCOPES}
    from fin2.verification.machine_compare import TOOL_VERSION
    out["tool"] = TOOL_VERSION
    # Only filings of 'pending' slots count: machine_pass.NEEDS_MACHINE_SQL claims pending
    # slots only, so counting filings inside has_issues/blocked slots made the daemon launch
    # workers every poll that could never claim anything (132 such filings, 2026-10-04).
    out["unchecked_pending_filings"] = conn.execute(text("""
        SELECT count(*) FROM verification.progress_filings pf
        JOIN verification.progress p USING (corp_code, fiscal_year, fiscal_period)
        LEFT JOIN verification.filing_loads fl USING (rcept_no)
        LEFT JOIN verification.machine_checks mc USING (rcept_no)
        WHERE pf.status = 'pending' AND p.status = 'pending'
          -- same condition as machine_pass.NEEDS_MACHINE_SQL (any verdict of another version)
          AND (mc.rcept_no IS NULL OR mc.load_seq IS DISTINCT FROM fl.load_seq
               OR mc.tool_version <> :t)"""),
        {"t": TOOL_VERSION}).scalar_one()
    # Table scopes: pending filings of pending slots the scope machine pass has not compared at the
    # current load / tool version (the scope runner waits for these like the report one does).
    from fin2.verification import machine_pass_scope as mps
    out["scope_unchecked_pending_filings"] = {
        sc: conn.execute(text("""
            SELECT count(*) FROM verification.scope_progress_filings pf
            JOIN verification.scope_progress p
              ON p.scope = pf.scope AND p.corp_code = pf.corp_code
             AND p.fiscal_year = pf.fiscal_year AND p.fiscal_period = pf.fiscal_period
            LEFT JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
            LEFT JOIN verification.scope_machine_checks mc
                   ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
            WHERE pf.scope = :sc AND pf.status = 'pending' AND p.status = 'pending'
              AND (mc.rcept_no IS NULL OR sl.rcept_no IS NULL
                   OR mc.load_seq IS DISTINCT FROM sl.load_seq OR mc.tool_version <> :tv)"""),
            {"sc": sc, "tv": mps.MODULES[sc].TOOL_VERSION}).scalar_one()
        for sc in mps.MODULES}
    # A passed-count drop is usually this, not a regression: trg_finalize_load demotes a
    # filing back to pending when a reload changes data that was already passed
    # (handoff docs/qa/handoff_2026-09-26_full_automation.md §4).
    out["reloaded_after_pass_24h"] = conn.execute(text("""
        SELECT count(*) FROM verification.progress_events
        WHERE action = 'reloaded_after_pass' AND at > now() - interval '24 hours'""")).scalar_one()
    return out


def status() -> dict:
    with engine.connect() as conn:
        machine = machine_status(conn)
        slots = dict(conn.execute(text(
            "SELECT status, count(*) FROM verification.progress GROUP BY 1")).fetchall())
        filings = dict(conn.execute(text(
            "SELECT status, count(*) FROM verification.progress_filings GROUP BY 1")).fetchall())
        issues = dict(conn.execute(text(
            "SELECT status, count(*) FROM verification.issues WHERE scope = 'report' "
            "GROUP BY 1")).fetchall())
        # The same figures for every scope side by side: the lines above are report_lines only, and
        # 12,000 waiting note filings did not show anywhere (2026-12-26).
        scopes = {"report": {"filings": filings, "issues": {k: v for k, v in issues.items() if k != "closed"},
                             "unchecked": machine["unchecked_pending_filings"],
                             "model_ready": machine["model_ready_slots"],
                             "audit_waiting": conn.execute(text("""
                                 SELECT count(*) FROM verification.machine_checks m
                                 JOIN verification.progress_filings pf USING (rcept_no)
                                 WHERE m.audit AND pf.status = 'pending'""")).scalar_one()}}
        for sc in ("biz", "note"):
            scopes[sc] = {
                "filings": dict(conn.execute(text("""
                    SELECT status, count(*) FROM verification.scope_progress_filings
                    WHERE scope = :sc GROUP BY 1"""), {"sc": sc}).fetchall()),
                "issues": dict(conn.execute(text("""
                    SELECT status, count(*) FROM verification.issues
                    WHERE scope = :sc AND status <> 'closed' GROUP BY 1"""), {"sc": sc}).fetchall()),
                "unchecked": machine["scope_unchecked_pending_filings"].get(sc, 0),
                "model_ready": machine["scope_model_ready_slots"].get(sc, 0),
                "audit_waiting": conn.execute(text("""
                    SELECT count(*) FROM verification.scope_machine_checks m
                    JOIN verification.scope_progress_filings pf USING (scope, rcept_no)
                    WHERE m.scope = :sc AND m.audit AND pf.status = 'pending'"""), {"sc": sc}).scalar_one()}
        corps_done = conn.execute(text("""
            SELECT count(*) FROM (SELECT corp_code FROM verification.progress
            GROUP BY corp_code HAVING bool_and(status = 'passed')) x""")).scalar_one()
        top200 = conn.execute(text("""
            SELECT count(*) FILTER (WHERE status = 'passed'), count(*)
            FROM verification.progress WHERE corp_rank <= 200""")).fetchone()
        in_progress = [dict(r) for r in conn.execute(text("""
            SELECT corp_code, fiscal_year, fiscal_period, claimed_by, lease_until
            FROM verification.progress WHERE status = 'in_progress'""")).mappings()]
        runs = dict(conn.execute(text("""
            SELECT outcome, count(*) FROM verification.runner_runs
            WHERE started_at > now() - interval '24 hours' GROUP BY 1""")).fetchall())
        pending_decisions = conn.execute(text(
            "SELECT count(*) FROM verification.decisions WHERE status = 'pending'")).scalar_one()
        db_size = conn.execute(text(
            "SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar_one()
        schema_size = conn.execute(text("""
            SELECT pg_size_pretty(coalesce(sum(pg_total_relation_size(c.oid)), 0))
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'verification' AND c.relkind IN ('r', 'm')""")).scalar_one()
    free_gb = shutil.disk_usage("/opt/homebrew/var").free / 2**30 if Path(
        "/opt/homebrew/var").exists() else None
    return {"slots": slots, "filings": filings, "issues": issues, "scopes": scopes, "corps_done": corps_done,
            "top200_passed": top200[0], "top200_total": top200[1], "in_progress": in_progress,
            "runs_24h": runs, "pending_decisions": pending_decisions, "machine": machine,
            "db_size": db_size,
            "verification_schema_size": schema_size,
            "disk_free_gb": round(free_gb, 1) if free_gb is not None else None,
            "at": datetime.now().isoformat(timespec="minutes")}
