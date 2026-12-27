"""Model-review side of the table scopes ('biz' = biz_section_tables, 'note' = note_lines).

The machine pass (machine_pass_scope) passes clean filings and registers findings as issues
itself. What is left for a model reviewer (design: docs/plans/verification_note_biz_expansion_design
 section 5 P5, campaign plan docs/plans/verification_note_biz_2014plus_campaign_2026-12-05.md):

- audit      : a clean filing drawn for the web-view audit (kv machine.audit_pct, same 1% as report_lines);
- no_source  : the machine had no source XML, so the model compares the DART web view itself;
- error      : the machine crashed on the file;
- no_structure with stored tables: the machine found no section but the DB holds tables.

A slot is the same CORP:YEAR:PERIOD key as in report_lines, but its state lives in scope_progress
(PK includes scope), so a report slot and a scope slot of the same company never collide.
This module mirrors the claim / pass / skip / issue / done / release life cycle of ops.py for a scope;
the report paths are untouched.
"""
from __future__ import annotations

import random
import re

from sqlalchemy import text

from collector.db import engine
from fin2.verification import ops
from fin2.verification.ops import DART_URL, MAX_RETRIES, LEASE_MINUTES, Slot, VqError

SCOPES = ("biz", "note")
AUDIT_BIZ_TABLES = 25        # stored biz tables shown per filing (random, seeded by rcept)
AUDIT_NOTE_TABLES = 8        # note tables shown per filing
MAX_ROWS_SHOWN = 40
MAX_COLS_SHOWN = 12

_PERIOD_ORDER = "CASE p.fiscal_period WHEN 'FY' THEN 4 WHEN 'Q3' THEN 3 WHEN 'H1' THEN 2 ELSE 1 END"


def _check_scope(scope: str) -> str:
    if scope not in SCOPES:
        raise VqError(f"scope 는 {'/'.join(SCOPES)} 중 하나 (받은 값 {scope!r})")
    return scope


def _tool(scope: str) -> str:
    from fin2.verification import machine_pass_scope as mps
    return mps.MODULES[scope].TOOL_VERSION


def model_target_sql() -> str:
    """Filings of a slot that need a model reviewer (alias pf = scope_progress_filings, p = slot)."""
    return """
        pf.scope = p.scope AND pf.corp_code = p.corp_code AND pf.fiscal_year = p.fiscal_year
        AND pf.fiscal_period = p.fiscal_period AND pf.status = 'pending'
        AND EXISTS (
            SELECT 1 FROM verification.scope_loads sl
            JOIN verification.scope_machine_checks mc
              ON mc.rcept_no = sl.rcept_no AND mc.scope = sl.scope
            WHERE sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
              AND mc.load_seq = sl.load_seq AND mc.tool_version = :tv
              AND (mc.audit OR mc.verdict IN ('no_source', 'error')
                   OR (mc.verdict = 'no_structure'
                       AND coalesce((mc.counts->>'db_tables')::int, 0) > 0)))"""


def model_ready_slots(conn, scope: str) -> int:
    """How many slots of the scope a model reviewer could claim now (read-only)."""
    _check_scope(scope)
    return conn.execute(text(f"""
        SELECT count(*) FROM verification.scope_progress p
        WHERE p.scope = :sc AND p.status = 'pending'
          AND EXISTS (SELECT 1 FROM verification.scope_progress_filings pf WHERE {model_target_sql()})"""),
        {"sc": scope, "tv": _tool(scope)}).scalar_one()


def _reap_expired(conn, scope: str) -> int:
    rows = conn.execute(text("""
        UPDATE verification.scope_progress
           SET status = CASE WHEN retry_count + 1 >= :mx THEN 'blocked' ELSE 'pending' END,
               retry_count = retry_count + 1, claimed_by = NULL, lease_until = NULL,
               note = CASE WHEN retry_count + 1 >= :mx
                           THEN left(coalesce(note || ' / ', '') || 'lease expired ' ||
                                     (retry_count + 1) || 'x -> blocked', 2000) ELSE note END,
               updated_at = now()
         WHERE scope = :sc AND status = 'in_progress' AND lease_until < now()
        RETURNING corp_code, fiscal_year, fiscal_period, status"""),
        {"sc": scope, "mx": MAX_RETRIES}).fetchall()
    for c, y, p, st in rows:
        if st != "blocked":
            conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                         {"sc": scope, "c": c, "y": y, "p": p})
    return len(rows)


def own_slot(scope: str) -> Slot | None:
    _check_scope(scope)
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT corp_code, fiscal_year, fiscal_period FROM verification.scope_progress
            WHERE scope = :sc AND status = 'in_progress' AND claimed_by = verification.actor()
            ORDER BY claimed_at LIMIT 1"""), {"sc": scope}).fetchone()
    return Slot(*row) if row else None


def claim(scope: str, slot: Slot | None = None, exclude: list[Slot] | None = None,
          lease_minutes: int = LEASE_MINUTES) -> Slot | None:
    """Claim the next model-ready slot of the scope (or a named one). Order: era, market-cap rank,
    latest year, latest period."""
    ops._require("verify")
    _check_scope(scope)
    with ops._Tx(evidence="scope claim") as conn:
        _reap_expired(conn, scope)
        if slot is None:
            excluded = [str(s) for s in (exclude or [])]
            row = conn.execute(text(f"""
                SELECT p.corp_code, p.fiscal_year, p.fiscal_period
                FROM verification.scope_progress p
                WHERE p.scope = :sc AND p.status = 'pending'
                  AND EXISTS (SELECT 1 FROM verification.scope_progress_filings pf
                               WHERE {model_target_sql()})
                  AND NOT (p.corp_code || ':' || p.fiscal_year || ':' || p.fiscal_period
                           = ANY(CAST(:excluded AS text[])))
                ORDER BY p.era_rank, p.corp_rank NULLS LAST, p.fiscal_year DESC, {_PERIOD_ORDER} DESC
                LIMIT 1
                FOR UPDATE OF p SKIP LOCKED"""),
                {"sc": scope, "tv": _tool(scope), "excluded": excluded}).fetchone()
            if row is None:
                return None
            slot = Slot(*row)
        got = conn.execute(text("""
            UPDATE verification.scope_progress
               SET status = 'in_progress', claimed_by = verification.actor(),
                   claimed_at = now(), lease_until = now() + make_interval(mins => :m),
                   updated_at = now()
             WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
               AND (status IN ('pending', 'has_issues')
                    OR (status = 'in_progress' AND claimed_by = verification.actor()))
            RETURNING 1"""), {**slot.params(), "sc": scope, "m": lease_minutes}).fetchone()
        if got is None:
            raise VqError(f"{scope} 슬롯 {slot} 는 지금 점유할 수 없다(다른 세션 점유 중이거나 passed/blocked).")
        for (rcept,) in conn.execute(text("""
                SELECT rcept_no FROM verification.scope_progress_filings
                WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
                {**slot.params(), "sc": scope}).fetchall():
            seq = conn.execute(text("SELECT verification.ensure_scope_baseline(:r, :sc)"),
                               {"r": rcept, "sc": scope}).scalar()
            conn.execute(text("UPDATE verification.scope_progress_filings SET claim_load_seq = :s "
                              "WHERE scope = :sc AND rcept_no = :r"), {"s": seq, "sc": scope, "r": rcept})
    return slot


def slot_status(scope: str, slot: Slot) -> str | None:
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT status FROM verification.scope_progress
            WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
            {**slot.params(), "sc": scope}).scalar()


def model_for(scope: str, slot: Slot, finding_model: str, full_model: str) -> tuple[str, str]:
    """Scope slots are always whole-table comparisons (audit / no source / error), the kind of work
    where the report model parity test (model_parity_2026-10-09.md) wants the full model."""
    d = slot_detail(scope, slot)
    for f in d["filings"]:
        if f["is_target"]:
            return full_model, f"full:{f['reason']}"
    return full_model, "full:none"


# ─────────────────────────────── show ───────────────────────────────
def _target_reason(f: dict) -> str | None:
    if f["status"] != "pending" or f.get("machine_verdict") is None or not f.get("machine_current"):
        return None
    if f.get("machine_audit"):
        return "audit"
    v = f["machine_verdict"]
    if v in ("no_source", "error"):
        return v
    if v == "no_structure" and int((f.get("machine_counts") or {}).get("db_tables") or 0) > 0:
        return "no_structure"
    return None


def slot_detail(scope: str, slot: Slot) -> dict:
    _check_scope(scope)
    with engine.connect() as conn:
        info = conn.execute(text("""
            SELECT p.*, c.corp_name, c.market FROM verification.scope_progress p
            JOIN corporations c USING (corp_code)
            WHERE p.scope = :sc AND p.corp_code = :c AND p.fiscal_year = :y
              AND p.fiscal_period = :p"""), {**slot.params(), "sc": scope}).mappings().fetchone()
        if info is None:
            raise VqError(f"{scope} 슬롯 {slot} 없음")
        filings = [dict(r) for r in conn.execute(text("""
            SELECT pf.*, f.report_nm, f.filed_at, f.report_type, sl.load_seq,
                   mc.verdict AS machine_verdict, mc.audit AS machine_audit,
                   mc.counts AS machine_counts, mc.findings AS machine_findings,
                   mc.tool_version AS machine_tool,
                   (mc.load_seq IS NOT DISTINCT FROM sl.load_seq AND mc.tool_version = :tv)
                       AS machine_current
            FROM verification.scope_progress_filings pf
            JOIN filings f USING (rcept_no)
            LEFT JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
            LEFT JOIN verification.scope_machine_checks mc
                   ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
            WHERE pf.scope = :sc AND pf.corp_code = :c AND pf.fiscal_year = :y
              AND pf.fiscal_period = :p
            ORDER BY pf.seq_in_slot, pf.rcept_no"""),
            {**slot.params(), "sc": scope, "tv": _tool(scope)}).mappings()]
        issues = [dict(r) for r in conn.execute(text("""
            SELECT issue_id, rcept_no, table_ref, account_label, column_label, error_type, status
            FROM verification.issues
            WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
              AND status <> 'closed' ORDER BY issue_id"""), {**slot.params(), "sc": scope}).mappings()]
    for f in filings:
        f["dart_url"] = DART_URL.format(rcept=f["rcept_no"])
        f["reason"] = _target_reason(f)
        f["is_target"] = f["reason"] is not None
    return {"scope": scope, "slot": dict(info), "filings": filings, "open_issues": issues}


def _cut(s, n=60) -> str:
    s = "" if s is None else str(s).replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def biz_tables(rcept: str) -> list[dict]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("""
            SELECT table_ord, domain, metric, grid FROM biz_section_tables
            WHERE rcept_no = :r ORDER BY table_ord"""), {"r": rcept}).mappings()]


def note_tables(rcept: str) -> list[dict]:
    """Tables of a filing's notes with at least 3 value cells: [{table_seq, basis, n, header}]."""
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("""
            SELECT table_seq, basis, count(*) AS n,
                   count(*) FILTER (WHERE value_won IS NOT NULL OR value_raw IS NOT NULL) AS n_val,
                   min(header_hint) AS header
            FROM note_lines WHERE rcept_no = :r AND table_seq IS NOT NULL AND source_doc IS NULL
            GROUP BY table_seq, basis
            HAVING count(*) FILTER (WHERE value_won IS NOT NULL OR value_raw IS NOT NULL) >= 3
            ORDER BY table_seq, basis"""), {"r": rcept}).mappings()]


def sample(items: list, k: int, seed: str) -> list:
    """Deterministic sample (same picks every time the slot is shown), original order kept."""
    if len(items) <= k:
        return list(items)
    rnd = random.Random(seed)
    picked = sorted(rnd.sample(range(len(items)), k))
    return [items[i] for i in picked]


def render_biz_table(t: dict) -> str:
    grid = t["grid"] or []
    out = [f"  ▸ 표 {t['table_ord']}  ({t['domain']}/{t['metric']})  {len(grid)}행"]
    for r, row in enumerate(grid[:MAX_ROWS_SHOWN]):
        out.append(f"    r{r}: " + " | ".join(_cut(c, 40) for c in row[:MAX_COLS_SHOWN]))
    if len(grid) > MAX_ROWS_SHOWN:
        out.append(f"    … (+{len(grid) - MAX_ROWS_SHOWN}행 생략)")
    return "\n".join(out)


_UNIT_RE = re.compile(r"단위\s*[:：]?\s*(?:[A-Za-z]{3}\s*,?\s*)?(억원|백만원|천원|만원|원)")
_UNIT_SCALE = {"원": 1, "천원": 1_000, "만원": 10_000, "백만원": 1_000_000, "억원": 100_000_000}


def _printed(vwon, col_label) -> str:
    """value_won is in won; show the number as printed in the table's declared unit when the
    column label carries one (`(단위: 천원)` -> 4,524,725,202,000 shown as 4,524,725,202 천원)."""
    m = _UNIT_RE.search(col_label or "")
    if m is None or vwon is None:
        return str(vwon)
    sc = _UNIT_SCALE[m.group(1)]
    if sc != 1 and vwon % sc == 0:
        return f"{vwon // sc:,}{m.group(1)}"
    return f"{vwon:,}원"


def render_note_table(rcept: str, t: dict) -> str:
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT row_order, col_index, label_raw, col_label, value_raw, value_won, header_hint
            FROM note_lines WHERE rcept_no = :r AND table_seq = :t AND basis IS NOT DISTINCT FROM :b AND source_doc IS NULL
            ORDER BY row_order, col_index"""), {"r": rcept, "t": t["table_seq"], "b": t["basis"]}).fetchall()
    return format_note_table(t, rows)


def format_note_table(t: dict, rows: list) -> str:
    """`rows` = (row_order, col_index, label_raw, col_label, value_raw, value_won, header_hint), in that order."""
    out = [f"  ▸ 주석 표 table_seq={t['table_seq']} basis={t['basis']}  DB행 {len(rows)}"
           + (f"  머리글힌트: {_cut(t['header'], 80)}" if t.get("header") else "")]
    by_row: dict = {}
    for ro, ci, label, col, vraw, vwon, _ in rows:
        by_row.setdefault(ro, {"label": label, "cells": []})["cells"].append(
            f"{_cut(col, 24) or 'c' + str(ci)}={vraw if vraw is not None else _printed(vwon, col)}")
    for n, (ro, v) in enumerate(by_row.items()):
        if n >= MAX_ROWS_SHOWN:
            out.append(f"    … (+{len(by_row) - MAX_ROWS_SHOWN}행 생략)")
            break
        out.append(f"    r{ro}: {_cut(v['label'], 50)} :: " + "; ".join(v["cells"][:MAX_COLS_SHOWN]))
    return "\n".join(out)


def render(scope: str, slot: Slot, *, detail: dict | None = None, note_data: dict | None = None) -> str:
    """The `show` text of a slot. `detail` / `note_data` ({rcept: (number of tables, [(table, rows)])}) replace
    what is read from the DB - the known-answer snapshots of scripts/verify_sim use that."""
    d = detail or slot_detail(scope, slot)
    info = d["slot"]
    lines = [f"[{scope}] 슬롯 {slot}  {info['corp_name']}({info['market']}) 상태={info['status']} "
             f"점유={info.get('claimed_by')}"]
    for f in d["filings"]:
        tag = f"★모델 대상({f['reason']})" if f["is_target"] else "(모델 대상 아님)"
        lines.append(f"  - {f['rcept_no']} seq{f['seq_in_slot']} {f['status']} {tag}  {f['report_nm']}")
        lines.append(f"      DART: {f['dart_url']}")
        if f.get("machine_verdict"):
            c = dict(f.get("machine_counts") or {})
            lines.append(f"      기계대조 {f['machine_tool']}: {f['machine_verdict']} "
                         f"{'(최신)' if f['machine_current'] else '(stale)'} {c}")
        if not f["is_target"]:
            continue
        lines.append("      ※ 아래 DB 표를 웹뷰의 같은 표와 셀 단위로 대조한다 (공백·&cr; 무시, 숫자·글자는 그대로).")
        if f["reason"] == "no_source":
            lines.append("      ※ 원문 XML 이 없어 기계가 대조하지 못했다. 웹뷰가 유일한 원문이다.")
        if scope == "biz":
            tables = biz_tables(f["rcept_no"])
            show = sample(tables, AUDIT_BIZ_TABLES, f["rcept_no"])
            lines.append(f"      저장 표 {len(tables)}개 중 {len(show)}개 표시"
                         + ("" if len(show) == len(tables) else "(무작위 고정 표본)"))
            for t in show:
                lines.append(render_biz_table(t))
        else:
            if note_data is not None:
                total, given = note_data[f["rcept_no"]]
                texts = [format_note_table(t, rows) for t, rows in given]
            else:
                tables = note_tables(f["rcept_no"])
                total = len(tables)
                texts = [render_note_table(f["rcept_no"], t)
                         for t in sample(tables, AUDIT_NOTE_TABLES, f["rcept_no"])]
            lines.append(f"      값 있는 주석 표 {total}개 중 {len(texts)}개 표시(무작위 고정 표본)")
            lines += texts
    if d["open_issues"]:
        lines.append(f"  미해결 이슈 {len(d['open_issues'])}건:")
        for i in d["open_issues"]:
            lines.append(f"    #{i['issue_id']} {i['rcept_no']} 표{i['table_ref']} {i['error_type']} "
                         f"{_cut(i['account_label'], 50)} [{i['status']}]")
    lines.append("")
    lines.append("판정: 모델 대상 필링마다 → 전부 일치하면 `pass`, 다르면 `issue add` 후 다음. "
                 "원문을 못 보면 pass 하지 말고 `done` 으로 돌려보낸다.")
    return "\n".join(lines)


# ─────────────────────────────── verdicts ───────────────────────────────
def _own_claim(conn, scope: str, slot: Slot) -> None:
    ok = conn.execute(text("""
        SELECT verification.actor_role() = 'admin' OR (status = 'in_progress'
               AND claimed_by = verification.actor())
        FROM verification.scope_progress
        WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
        {**slot.params(), "sc": scope}).scalar()
    if not ok:
        raise VqError(f"{scope} 슬롯 {slot} 는 이 세션이 점유한 슬롯이 아니다.")


def _filing(conn, scope: str, rcept: str) -> dict:
    row = conn.execute(text("""
        SELECT pf.*, sl.load_seq FROM verification.scope_progress_filings pf
        LEFT JOIN verification.scope_loads sl ON sl.rcept_no = pf.rcept_no AND sl.scope = pf.scope
        WHERE pf.scope = :sc AND pf.rcept_no = :r"""), {"sc": scope, "r": rcept}).mappings().fetchone()
    if row is None:
        raise VqError(f"{rcept} 는 {scope} 검증 대상 필링이 아니다")
    return dict(row)


def _guard(conn, scope: str, rcept: str) -> tuple[dict, Slot]:
    f = _filing(conn, scope, rcept)
    slot = Slot(f["corp_code"], f["fiscal_year"], f["fiscal_period"])
    _own_claim(conn, scope, slot)
    if f["claim_load_seq"] is not None and f["load_seq"] != f["claim_load_seq"]:
        raise VqError(f"{rcept} 는 점유 이후 재적재됐다(load_seq {f['claim_load_seq']} → "
                      f"{f['load_seq']}). `show` 로 다시 확인할 것.")
    return f, slot


def pass_filing(scope: str, rcept: str, note: str | None) -> dict:
    ops._require("verify")
    _check_scope(scope)
    with ops._Tx(evidence=note or "scope pass") as conn:
        f, slot = _guard(conn, scope, rcept)
        if f["status"] != "pending":
            raise VqError(f"{rcept} 는 pending 이 아니다({f['status']})")
        n_open = conn.execute(text("""
            SELECT count(*) FROM verification.issues
            WHERE scope = :sc AND rcept_no = :r AND status <> 'closed'"""),
            {"sc": scope, "r": rcept}).scalar()
        if n_open:
            raise VqError(f"{rcept} 에 미해결 이슈 {n_open}건 — pass 할 수 없다")
        conn.execute(text("""
            UPDATE verification.scope_progress_filings
               SET status = 'passed', verified_load_seq = :s, verified_scopes = NULL,
                   verified_at = now(), verified_by = verification.actor(),
                   note = left(:n, 2000), updated_at = now()
             WHERE scope = :sc AND rcept_no = :r"""),
            {"s": f["load_seq"], "n": f"[model {scope}] {note or ''}", "sc": scope, "r": rcept})
        conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                     {"sc": scope, **slot.params()})
    return {"scope": scope, "rcept_no": rcept, "status": "passed"}


def skip_filing(scope: str, rcept: str, note: str) -> dict:
    ops._require("verify")
    _check_scope(scope)
    if not note:
        raise VqError("skip 에는 --note(사유)가 필수")
    with ops._Tx(evidence=note) as conn:
        f, slot = _guard(conn, scope, rcept)
        conn.execute(text("""
            UPDATE verification.scope_progress_filings
               SET status = 'skipped', verified_at = now(), verified_by = verification.actor(),
                   note = left(:n, 2000), updated_at = now()
             WHERE scope = :sc AND rcept_no = :r"""), {"n": note, "sc": scope, "r": rcept})
        conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                     {"sc": scope, **slot.params()})
    return {"scope": scope, "rcept_no": rcept, "status": "skipped"}


_REQUIRED = ("table_ref", "account_label", "error_type", "evidence")


def add_issues(scope: str, rcept: str, items: list[dict]) -> list[int]:
    """Register model-found issues of a claimed filing. Items: table_ref (biz table_ord / note
    table_seq), account_label (row label), column_label, error_type, evidence, optional
    db_label / source_value_raw / db_value / source_value; note items also need basis."""
    from fin2.verification import scope_issues
    ops._require("verify")
    _check_scope(scope)
    with ops._Tx() as conn:
        _guard(conn, scope, rcept)
    clean = []
    for it in items:
        miss = [k for k in _REQUIRED if not it.get(k)]
        if miss:
            raise VqError(f"이슈 항목에 필수 칸 없음: {miss} — {it}")
        if scope == "note" and not it.get("basis"):
            raise VqError(f"note 이슈는 basis(consolidated/separate)가 필수 — {it}")
        it = dict(it)
        it["scope"] = scope
        it["table_ref"] = str(it["table_ref"])
        it["statement"] = scope.upper()
        if scope == "biz":
            it.pop("basis", None)
        it["evidence"] = f"[model {scope}] {it['evidence']}"
        clean.append(it)
    return scope_issues.register(scope, rcept, clean)


def done(scope: str, slot: Slot | None = None) -> dict:
    ops._require("verify")
    _check_scope(scope)
    slot = slot or own_slot(scope)
    if slot is None:
        raise VqError("점유 중인 슬롯이 없다")
    with ops._Tx(evidence="scope done") as conn:
        _own_claim(conn, scope, slot)
        conn.execute(text("""
            UPDATE verification.scope_progress
               SET status = 'pending', claimed_by = NULL, lease_until = NULL, updated_at = now()
             WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
            {**slot.params(), "sc": scope})
        conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                     {**slot.params(), "sc": scope})
        st = conn.execute(text("""
            SELECT status FROM verification.scope_progress
            WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p"""),
            {**slot.params(), "sc": scope}).scalar_one()
        left = conn.execute(text(f"""
            SELECT array_agg(pf.rcept_no) FROM verification.scope_progress_filings pf
            JOIN verification.scope_progress p
              ON p.scope = pf.scope AND p.corp_code = pf.corp_code
             AND p.fiscal_year = pf.fiscal_year AND p.fiscal_period = pf.fiscal_period
            WHERE p.corp_code = :c AND p.fiscal_year = :y AND p.fiscal_period = :p
              AND {model_target_sql()}"""),
            {**slot.params(), "sc": scope, "tv": _tool(scope)}).scalar()
    outcome = {"passed": "passed", "has_issues": "has_issues"}.get(st, "incomplete")
    return {"scope": scope, "slot": str(slot), "status": st, "outcome": outcome,
            "unverified_model_targets": left or []}


def release(scope: str, slot: Slot, *, failed: bool, note: str | None = None) -> dict:
    """Runner-side release after a run that did not call `done` (crash / timeout / deferral)."""
    _check_scope(scope)
    with ops._Tx(evidence=note or "runner release") as conn:
        row = conn.execute(text("""
            UPDATE verification.scope_progress
               SET status = CASE WHEN :f AND retry_count + 1 >= :mx THEN 'blocked'
                                 ELSE 'pending' END,
                   retry_count = retry_count + CASE WHEN :f THEN 1 ELSE 0 END,
                   claimed_by = NULL, lease_until = NULL,
                   note = CASE WHEN :n IS NULL THEN note ELSE left(:n, 2000) END,
                   updated_at = now()
             WHERE scope = :sc AND corp_code = :c AND fiscal_year = :y AND fiscal_period = :p
               AND status = 'in_progress'
            RETURNING status"""), {**slot.params(), "sc": scope, "f": failed, "mx": MAX_RETRIES,
                                   "n": note}).fetchone()
        if row and row[0] != "blocked":
            conn.execute(text("SELECT verification.refresh_scope_slot(:sc, :c, :y, :p)"),
                         {**slot.params(), "sc": scope})
    return {"scope": scope, "slot": str(slot), "status": row[0] if row else None}
