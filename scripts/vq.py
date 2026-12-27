#!/usr/bin/env python
"""verification 캠페인 CLI — 모든 상태는 DB(verification 스키마)에 있다.

설계: docs/plans/verification_schema_two_worktree_design_2026-09-24.md
운영: docs/verification/WORKFLOW.md

역할은 DB 계정이 정한다(워크트리 .env 의 DATABASE_URL):
  검증 camp_run        (tjf_verify)  next · show · pass · skip · issue add · done · recheck · close · reopen
                                     · withdraw-released (러너가 자동 실행)
  수정 camp_err_review (tjf_fix)     fix-queue · batch … · ask · decision …
  main                 (관리자)       admin …

자주 쓰는 명령:
  python scripts/vq.py whoami
  python scripts/vq.py status
  python scripts/vq.py next                                   # 검증: 이어하기/다음 슬롯 점유
  python scripts/vq.py pass --rcept R --verified-scopes sep-bs,sep-is,... --note "..."
  python scripts/vq.py issue add --rcept R --json-file issues.json
  python scripts/vq.py done
  python scripts/vq.py fix-queue                              # 수정: 오류유형별 대기열
  python scripts/vq.py batch new --type sign_flip --title "..." [--rule R167]
  python scripts/vq.py batch reload 3
  python scripts/vq.py batch mark-fixed 3
  python scripts/vq.py batch mark-fixed 3 --exclude 11,12 --verdict no_fix --note "원문결함 근거"
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from fin2.verification import ops  # noqa: E402
from fin2.verification.ops import Slot, VqError  # noqa: E402


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, indent=1)


def _scopes_fmt(d: dict | None) -> str:
    return ", ".join(f"{k}={v}" for k, v in (d or {}).items()) or "(적재 행 없음)"


# ─────────────────────────────── common ───────────────────────────────
def cmd_whoami(a):
    print(_j(ops.whoami()))


def cmd_ops_state(a):
    from fin2.verification import ops_report
    print(_j(ops_report.state()))


def cmd_ops_report(a):
    """Preview of the 08:00 operation report (nothing is sent)."""
    from fin2.verification import ops_report
    print(ops_report.build_report(None)[0])


def cmd_status(a):
    st = ops.status()
    if a.json:
        print(_j(st))
        return
    print(f"[verification 현황 {st['at']}]")
    print("  영역별 (필링 상태 · 안 닫힌 이슈 · 기계 미대조 · 모델 대기 슬롯 · 표본 대기):")
    for name, sc in (("본문", "report"), ("biz", "biz"), ("note", "note")):
        x = st["scopes"][sc]
        print(f"    {name:5s} {x['filings']} · {x['issues'] or '없음'} · {x['unchecked']} · {x['model_ready']} · "
              f"{x['audit_waiting']}")
    print("  ── 아래는 본문(report) 기준 ──")
    print(f"  슬롯   : {st['slots']}")
    print(f"  필링   : {st['filings']}")
    print(f"  이슈   : {st['issues']}")
    print(f"  완료 회사: {st['corps_done']}사 · 시총 상위200 슬롯 passed "
          f"{st['top200_passed']}/{st['top200_total']}")
    print(f"  점유 중 : {[(r['corp_code'], r['fiscal_year'], r['fiscal_period'], r['claimed_by']) for r in st['in_progress']]}")
    print(f"  러너 24h: {st['runs_24h']} · 대기 판단 {st['pending_decisions']}건")
    m = st["machine"]
    print(f"  기계대조: 게이트={m['gate']} · 현재판정 {m['current']} · audit {m['audit']} · "
          f"stale {m['stale']} · 미대조 pending 필링 {m['unchecked_pending_filings']}")
    print(f"  재적재 역행(24h): passed → pending {m['reloaded_after_pass_24h']}건"
          " (수정 워크트리 재적재로 재검증 필요해진 것 — 정상 동작)")
    warn = " ★경고: 50GB 미만" if (st["disk_free_gb"] or 999) < 50 else ""
    print(f"  디스크 : DB {st['db_size']} · verification {st['verification_schema_size']} · "
          f"여유 {st['disk_free_gb']} GB{warn}")


# ─────────────────────────────── verify ───────────────────────────────
def _print_detail(d: dict, csvs: dict[str, str] | None) -> None:
    s = d["slot"]
    print(f"\n■ 슬롯 {s['corp_code']}:{s['fiscal_year']}:{s['fiscal_period']}  "
          f"{s['corp_name']} ({s['market']}, 시총순위 {s['corp_rank']})  상태={s['status']}"
          f"  점유={s['claimed_by']} ~{s['lease_until']}")
    for f in d["filings"]:
        print(f"\n  [{f['seq_in_slot']}] {f['rcept_no']} {f['report_nm']} (접수 {f['filed_at']})"
              f"{' ·정정' if f['is_amendment'] else ''}  상태={f['status']}")
        print(f"      DART: {f['dart_url']}")
        if csvs and f["rcept_no"] in csvs:
            print(f"      CSV : {csvs[f['rcept_no']]}")
        print(f"      적재: load_seq={f['load_seq']} parser={f['parser_commit']} "
              f"({'baseline' if f['baseline'] else f['loaded_at']})")
        print(f"      scope 행수: {_scopes_fmt(f['scope_rows'])}")
        print(f"      → pass 시 --verified-scopes {','.join(f['scope_rows'])}")
        if f["changed_since_verified"] is not None:
            print(f"      ★이전 판정({f['verified_at']}) 이후 바뀐 scope: "
                  f"{f['changed_since_verified'] or '없음'} — 바뀐 scope 만 원문 재대조")
        for other, same in f["identical_to_earlier"].items():
            print(f"      = {other} 와 byte-identical: {','.join(same)}")
        _print_machine(f)
    if d.get("no_fix_cells"):
        print("\n  ★이미 결론난 셀(수정쪽 no_fix — 지금 DB 가 정답). 재조사·재등록·reopen 하지 않는다"
              "(DB 값이 같으면 issue add 가 자동으로 건너뜀. 결론에 대한 이견은 사람만 다룬다):")
        for i in d["no_fix_cells"]:
            print(f"    #{i['issue_id']} {i['rcept_no']} {i['basis']}/{i['statement']} "
                  f"{i['account_label']}{'/' + i['column_label'] if i['column_label'] else ''} "
                  f"DB={i['db_value']} 원문={i['source_value_raw']} ({i['error_type']})")
            print(f"        결론: {i['verdict']}")
    if d["open_issues"]:
        print("\n  미해결 이슈:")
        for i in d["open_issues"]:
            print(f"    #{i['issue_id']} [{i['status']}] {i['rcept_no']} {i['basis']}/{i['statement']} "
                  f"{i['account_label']}{'/' + i['column_label'] if i['column_label'] else ''} "
                  f"DB={i['db_value']} 원문={i['source_value_raw']} ({i['error_type']})")


def _print_machine(f: dict) -> None:
    """Machine comparison result the model reviewer works from (design: machine_compare)."""
    v = f.get("machine_verdict")
    # wording follows docs/verification/verify_prompt.md step 3 (2026-10-09): a filing without a
    # current machine check is left pending - the machine compares it first
    if v is None:
        print("      기계대조: 없음 → 이 필링은 대조하지 않고 pending 으로 둔다(기계가 먼저 대조)")
        return
    if not f.get("machine_current"):
        print(f"      기계대조: {v} (stale — 재적재 이후 판정) → 이 필링은 대조하지 않고 pending 으로 둔다(기계가 다시 대조)")
        return
    if f.get("machine_audit"):
        print("      기계대조: clean 이지만 1% 표본 재확인 대상(audit) → ★적재 scope 전체를 웹뷰로 대조"
              f" {f.get('machine_counts')}")
        # verify_prompt v7: in an audit filing the identities (SCE 1/2, BS 4) come from these
        # machine findings, not from the model's own arithmetic
        _print_findings(f)
        return
    if v in ("no_source", "no_structure", "error"):
        if not f.get("scope_rows"):
            print(f"      기계대조: {v} · 적재 행 없음 → verify_prompt 5번 '적재 0행 필링'")
        else:
            print(f"      기계대조: {v} → 기계가 판단 못함, 적재 scope 전체를 웹뷰로 대조")
        return
    print(f"      기계대조: {v} {f.get('machine_counts')}")
    if v == "clean":
        print("      → 기계가 이미 pass 했다. 할 일 없음")
    if v != "mismatch":
        return
    print("      ★아래 발견 항목만 웹뷰에서 확인한다(나머지 셀은 기계가 원문과 일치 확인):")
    _print_findings(f)


def _print_findings(f: dict) -> None:
    for i, x in enumerate(f.get("machine_findings") or [], 1):
        x = dict(x)
        kind = x.pop("kind")
        where = "/".join(str(x.pop(k)) for k in ("basis", "statement") if k in x)
        if kind != "no_table":
            x.pop("table_seq", None)
        # full line: block_end / db_col sit at the end and a cut hid them (2026-10-09)
        print(f"        {i:>3}. [{kind}] {where} {json.dumps(x, ensure_ascii=False, default=str)}")


def _show(slot: Slot, a) -> None:
    d = ops.slot_detail(slot)
    csvs = None if getattr(a, "no_csv", False) else ops.write_review_csvs(slot, d)
    if getattr(a, "json", False):
        print(_j({**d, "csvs": csvs}))
    else:
        _print_detail(d, csvs)


def cmd_next(a):
    slot = ops.own_slot()
    if slot:
        print(f"이어하기: 이 세션이 점유 중인 슬롯 {slot}")
    else:
        slot = ops.claim()
        if slot is None:
            print("대기 슬롯 없음")
            return
        print(f"점유: {slot}")
    _show(slot, a)


def _scope(a) -> str:
    return getattr(a, "scope", None) or "report"


def cmd_claim(a):
    exclude = [Slot.parse(x) for x in (a.exclude or [])]
    if _scope(a) != "report":
        from fin2.verification import scope_review
        slot = scope_review.claim(_scope(a), Slot.parse(a.slot) if a.slot else None, exclude=exclude)
    else:
        slot = ops.claim(Slot.parse(a.slot) if a.slot else None, exclude=exclude)
    if a.json:
        print(json.dumps({"slot": str(slot) if slot else None}))
    else:
        print(slot or "대기 슬롯 없음")


def cmd_show(a):
    if _scope(a) != "report":
        from fin2.verification import scope_review
        slot = Slot.parse(a.slot) if a.slot else scope_review.own_slot(_scope(a))
        if slot is None:
            raise VqError("점유 중인 슬롯이 없다 — 슬롯을 지정하거나 `claim --scope`")
        print(scope_review.render(_scope(a), slot))
        return
    slot = Slot.parse(a.slot) if a.slot else ops.own_slot()
    if slot is None:
        raise VqError("점유 중인 슬롯이 없다 — 슬롯을 지정하거나 `next`")
    _show(slot, a)


def cmd_stale_tabs(a):
    """Of the given rcepts (open DART tabs), print those safe to close: campaign filings whose
    slot is not being verified right now. Non-campaign rcepts are left out (user's tabs)."""
    from collector.db import engine
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT pf.rcept_no FROM verification.progress_filings pf
            JOIN verification.progress p USING (corp_code, fiscal_year, fiscal_period)
            WHERE pf.rcept_no = ANY(:rs) AND p.status <> 'in_progress'
              AND NOT EXISTS (SELECT 1 FROM verification.scope_progress sp
                               WHERE sp.corp_code = pf.corp_code AND sp.fiscal_year = pf.fiscal_year
                                 AND sp.fiscal_period = pf.fiscal_period AND sp.status = 'in_progress')"""),
            {"rs": list(dict.fromkeys(a.rcepts))}).fetchall()
    print(" ".join(r[0] for r in rows))


def cmd_rcepts(a):
    d = ops.slot_detail(Slot.parse(a.slot))
    print(" ".join(f["rcept_no"] for f in d["filings"]))


def cmd_pass(a):
    if _scope(a) != "report":
        from fin2.verification import scope_review
        print(_j(scope_review.pass_filing(_scope(a), a.rcept, a.note)))
        return
    scopes = [s.strip() for s in a.verified_scopes.split(",") if s.strip()]
    print(_j(ops.pass_filing(a.rcept, scopes, a.note)))


def cmd_skip(a):
    if _scope(a) != "report":
        from fin2.verification import scope_review
        print(_j(scope_review.skip_filing(_scope(a), a.rcept, a.note)))
        return
    print(_j(ops.skip_filing(a.rcept, a.note)))


def cmd_issue_add(a):
    if _scope(a) != "report":
        from fin2.verification import scope_review
        # The model session cannot Write files (dontAsk mode), so the items also come inline (--items).
        if a.items:
            items = json.loads(a.items)
        elif a.json_file:
            items = json.loads(Path(a.json_file).read_text(encoding="utf-8"))
        else:
            raise VqError("note/biz 이슈는 --items '<JSON 배열>' 또는 --json-file 로 등록한다"
                          "(항목: table_ref, account_label, column_label, error_type, evidence, ...)")
        items = items if isinstance(items, list) else [items]
        ids = scope_review.add_issues(_scope(a), a.rcept, items)
        print(f"이슈 등록 {len(ids)}건: {ids}")
        return
    if a.json_file:
        items = json.loads(Path(a.json_file).read_text(encoding="utf-8"))
        items = items if isinstance(items, list) else [items]
    else:
        items = [{k: getattr(a, k) for k in ops._ISSUE_FIELDS if getattr(a, k, None) is not None}]
    suppressed: list[dict] = []
    already: list[dict] = []
    ids = ops.add_issues(a.rcept, items, suppressed, already)
    print(f"이슈 등록 {len(ids)}건: {ids}")
    if already:
        print(f"★등록 안 함 {len(already)}건 — 이미 미해결 이슈가 걸린 셀(다시 등록하지 않는다):")
        for x in already:
            print(f"    {x['account_label']}{'/' + x['column_label'] if x['column_label'] else ''} → #{x['issue_id']}")
    if suppressed:
        print(f"★등록 안 함 {len(suppressed)}건 — 수정쪽이 이미 '코드수정 불필요'로 결론낸 셀(DB 값 동일). "
              f"등록하지 않은 것으로 센다(검증 러너는 다투지 않는다):")
        for x in suppressed:
            print(f"    {x['account_label']}{'/' + x['column_label'] if x['column_label'] else ''} "
                  f"DB={x['db_value']} → 이전 #{x['prior_issue_id']}: {x['prior_verdict'][:160]}")
        if not ids:
            print("    이 필링에 다른 불일치가 없으면 이슈 없이 pass 한다.")


def cmd_done(a):
    if _scope(a) != "report":
        from fin2.verification import scope_review
        res = scope_review.done(_scope(a), Slot.parse(a.slot) if a.slot else None)
    else:
        res = ops.done(Slot.parse(a.slot) if a.slot else None)
    print(json.dumps(res, ensure_ascii=False) if a.json else _j(res))


def cmd_recheck(a):
    rows = ops.recheck_list(Slot.parse(a.slot) if a.slot else None)
    if not rows:
        print("재확인 대기(fixed) 이슈 없음")
    for r in rows:
        print(f"#{r['issue_id']} {r['corp_code']}:{r['fiscal_year']}:{r['fiscal_period']} {r['rcept_no']} "
              f"{r['basis']}/{r['statement']} {r['account_label']}"
              f"{'/' + r['column_label'] if r['column_label'] else ''}  원문={r['source_value_raw']}"
              f"({r['source_unit']}) 등록시DB={r['db_value']} 현재DB={r['db_value_now']}  "
              f"fix={r['fixed_parser_commit']} batch={r['fix_batch_id']} {r['rule_id'] or ''}")
        if r.get("db_blocks_now"):
            print(f"    현재DB(기간블록별)={', '.join(r['db_blocks_now'])}")
        if r.get("reopen_count"):
            print(f"    ★과거 재오픈 {r['reopen_count']}회 — 이번에도 reopen 하기 전에 "
                  f"recheck 판정 로직 자체의 오판(거짓 reopen) 가능성부터 의심할 것")
        print(f"    {r['dart_url']}")


def cmd_identity(a):
    """Identity arithmetic for the reviewer (verify_prompt '닫힘'): sum the terms, compare with the
    total, tolerance = display unit x ceil(non-zero printed numbers / 2) - no mental arithmetic."""
    from fin2.verification.machine_compare import identity_tolerance
    units = {"원": 1, "천원": 1_000, "백만원": 1_000_000, "억원": 100_000_000}

    def num(x: str) -> float:
        x = x.strip().replace(",", "").replace("△", "-")
        if x.startswith("(") and x.endswith(")"):
            x = "-" + x[1:-1]
        return float(x or 0)

    if a.unit not in units and a.unit != "주당":
        raise VqError(f"--unit 은 {', '.join(units)}, 주당 중 하나")
    terms = [num(t) for t in a.terms.split(";") if t.strip()]
    total = num(a.total)
    n = sum(1 for t in terms if t) + (1 if total else 0)
    # the numbers are given as printed (display unit), so the tolerance is in display units too
    unit = float(a.eps_unit) if a.unit == "주당" else 1
    tol = identity_tolerance(n) * unit
    got = sum(terms)
    diff = total - got
    print(json.dumps({"sum": got, "total": total, "diff": diff, "terms": n, "tolerance": tol, "unit": a.unit,
                      "closed": abs(diff) <= tol}, ensure_ascii=False))


def cmd_close(a):
    print(_j(ops.transition(a.issue_id, "closed", a.evidence)))


def cmd_reopen(a):
    print(_j(ops.transition(a.issue_id, "reopened", a.evidence)))


def cmd_withdraw(a):
    print(_j(ops.transition(a.issue_id, "closed", "[withdrawn] " + a.evidence)))


def cmd_withdraw_released(a):
    ids = [int(x) for x in a.ids.split(",")] if a.ids else None
    res = ops.withdraw_released(dry_run=a.dry_run, ids=ids)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
        return
    if a.dry_run:
        for iid, r, ev in res["withdrawn"]:
            print(f"#{iid} {r}  {ev}")
        print(f"(dry-run) withdraw 대상 {len(res['withdrawn'])}건")
        return
    print(f"withdraw {len(res['withdrawn'])}건 {res['withdrawn']} · "
          f"재검증 없이 pass 된 필링 {len(res['passed_filings'])} {res['passed_filings']}")


# ─────────────────────────────── fix ───────────────────────────────
def cmd_fix_queue(a):
    q = ops.fix_queue(getattr(a, "scope", "report"))
    if a.json:
        print(_j(q))
        return
    if q["decisions"]:
        print("■ 판단")
        for d in q["decisions"]:
            ans = f"→ {d['answer_key'] or ''} {d['answer_text'] or ''}".strip() if d["status"] == "answered" else ""
            print(f"  #{d['decision_id']} [{d['status']}] batch={d['batch_id']} {d['question']} {ans}")
    print("■ 진행 중 배치 (답이 온 판단이 걸린 배치 → reloading → 나머지 순)")
    for b in q["batches"] or []:
        print(f"  batch {b['batch_id']} [{b['status']}] {b['error_type']} {b['rule_id'] or ''} "
              f"{b['title']} — fixing {b['n_fixing']}건, 재적재 대기 {b['n_to_reload']}건"
              f"{', ★재적재 실패 %d건' % b['n_failed'] if b['n_failed'] else ''}"
              f"{', ★답 도착' if b['n_answered'] else ''}")
    if not q["batches"]:
        print("  없음")
    print("■ 미배정 이슈 (error_type 별)")
    for g in q["groups"] or []:
        warn = f" ★이전 배치에서 제외된 이력 {g['n_released_fp']}건(issues --type 으로 사유 확인)" \
            if g["n_released_fp"] else ""
        print(f"  {g['error_type']:17s} {g['label_ko']:10s} 이슈 {g['n_issues']:4d} · 필링 {g['n_filings']} · "
              f"회사 {g['n_corps']} · 재오픈 {g['n_reopened']} (첫 이슈 #{g['first_issue']}){warn}")
    if not q["groups"]:
        print("  없음")
    if q.get("pending_withdraw"):
        print(f"■ no_fix 반려 → verify 자동 withdraw 대기 {q['pending_withdraw']}건 (위 목록에서 제외됨, 손댈 것 없음)")
    if q.get("held"):
        held = " · ".join(f"{h['error_type']} {h['n']}" for h in q["held"])
        print(f"■ 보류(defer 반려·동결, 위 목록과 batch new 기본 수집에서 제외): {held} "
              f"— 목록은 `vq.py issues --type <유형> --held`")


def cmd_issues(a):
    for r in ops.issues_of_type(a.type, held=getattr(a, "held", False),
                                scope=getattr(a, "scope", "report")):
        tref = f"[표 {r['table_ref']}]" if r.get("table_ref") else ""
        print(f"#{r['issue_id']} [{r['status']}] {r['corp_name']} {r['fiscal_year']}{r['fiscal_period']} "
              f"{r['rcept_no']} {r['basis']}/{r['statement']}{tref} {r['account_label']}"
              f"{'/' + r['column_label'] if r['column_label'] else ''} DB={r['db_value']} "
              f"원문={r['source_value_raw']}({r['source_unit']})")
        if r["evidence"]:
            print(f"    근거: {r['evidence'][:300]}")
        # ★2026-09-30 — reopened가 몇 번째인지, 직전 fix 시도가 뭐였는지 fix가 바로 보게 한다.
        # (재오픈 이력을 안 보고 매번 처음부터 재조사하는 반복을 막기 위함 — 사용자 지시)
        if r["reopen_count"]:
            print(f"    ★재오픈 {r['reopen_count']}회 — 직전 fix: batch={r['fix_batch_id']} "
                  f"commit={r['fixed_parser_commit']}")
            if r["last_reopen_evidence"]:
                print(f"    마지막 재오픈 사유({r['last_reopen_actor']}, {r['last_reopen_at']}): "
                      f"{r['last_reopen_evidence'][:300]}")
        # ★2026-09-30 — batch #59 실사례: --exclude로 풀린 이슈가 맨 open으로 fix_queue에
        # 재등장해 다음 세션이 처음부터 재조사했다. ★2026-10-03 — `--verdict no_fix` 반려는
        # verify 러너가 자동 withdraw 하고 이 목록에서도 빠진다. 여기 남는 건 defer(결함은
        # 맞고 미룸) 또는 --verdict 도입 전 반려 — 제외 사유를 먼저 읽고 판단한다.
        if r.get("released_note"):
            print(f"    ★이전 batch #{r['released_batch_id']}에서 제외됨({r['released_at']}) — "
                  f"사유를 먼저 읽을 것. 지금 DB 가 정답(no_fix)이면 `batch new --issues {r['issue_id']}` 로 "
                  f"묶어 `batch mark-fixed --exclude {r['issue_id']} --verdict no_fix` 로 반려")
            print(f"    제외 사유: {r['released_note'][:300]}")


def _issue_ids(inline, file, flag: str):
    """Ids from `--<flag> 1,2` or `--<flag>-file` (comma/whitespace separated, for lists too long
    for a command line). None = neither given; an empty list is refused."""
    if inline is not None and file is not None:
        raise VqError(f"--{flag} 와 --{flag}-file 은 함께 쓸 수 없다")
    if file is not None:
        inline = Path(file).read_text(encoding="utf-8")
    if inline is None:
        return None
    ids = [int(x) for x in inline.replace(",", " ").split()]
    if not ids:
        # an empty list used to mean "every unassigned issue of the type" (memory: R207 batch)
        raise VqError(f"--{flag} 가 비어 있다 — 그 유형 전부를 모으려면 --{flag} 를 빼고 실행한다")
    return ids


def cmd_batch_new(a):
    ids = _issue_ids(a.issues, getattr(a, "issues_file", None), "issues")
    print(_j(ops.batch_new(a.type, a.title, ids, a.rule, getattr(a, "scope", "report"))))


def cmd_batch_add(a):
    rcepts = [t.strip() for t in Path(a.rcept_file).read_text(encoding="utf-8").split() if t.strip()]
    print(f"대상 추가 {ops.batch_add_targets(a.batch_id, rcepts)}건 (입력 {len(rcepts)})")


def cmd_batch_reload(a):
    shard = tuple(int(x) for x in a.shard.split("/")) if a.shard else None
    print(_j(ops.batch_reload(a.batch_id, a.limit, shard=shard, use_sd=a.sd)))


def cmd_batch_mark_fixed(a):
    exclude = _issue_ids(a.exclude, getattr(a, "exclude_file", None), "exclude") or []
    print(_j(ops.batch_mark_fixed(a.batch_id, exclude=exclude, exclude_note=a.note,
                                  verdict=a.verdict, release_only=a.release_only)))


def cmd_batch_set(a):
    ops.batch_set(a.batch_id, status=a.status, rule_id=a.rule, note=a.note)
    print("ok")


def cmd_batch_status(a):
    print(_j(ops.batch_info(a.batch_id)))


def cmd_source_check(a):
    """Exit 1 when the source storage is down (the machine daemon asks before every pass)."""
    from fin2.verification import source_files
    if not source_files.store_available():
        raise VqError(f"원문 저장소에 접근할 수 없다: {source_files.RAW_REPORT}")
    print("ok")


def cmd_ask(a):
    from fin2.verification import decisions as dz
    opts = [dz.parse_option(o) for o in a.option]
    res = dz.ask(category=a.category, question=a.question, options=opts,
                 recommended=a.recommend, dedupe_key=a.key or a.question,
                 batch_id=a.batch, issue_id=a.issue, expires_hours=a.expires_hours,
                 apply_default=not a.no_default)
    print(_j(res))


def cmd_decision(a):
    from fin2.verification import decisions as dz
    if a.action == "list":
        print(_j(dz.pending()))
    elif a.action == "wait":
        print(_j(dz.wait(a.id, a.timeout)))
    elif a.action == "answer":
        print(dz.answer_terminal(a.id, a.key, a.text))
    elif a.action == "cancel":
        dz.cancel(a.id, a.text or "cancelled")
        print("cancelled")


# ─────────────────────────────── runner ───────────────────────────────
def cmd_runner(a):
    from fin2.verification import runner
    if a.action == "start":
        print(runner.start(Slot.parse(a.slot), a.model, _scope(a)))
    elif a.action == "finish":
        res = runner.finish(a.run_id, Path(a.log), a.exit_code)
        if a.task:
            from fin2.verification import model_policy as mp
            mp.record(runner="verify", task=a.task, key=f"verify:{_scope(a)}:{a.slot}", outcome=res["outcome"],
                      model=a.model, effort=a.effort, log=Path(a.log), escalated=a.escalated, evidence=a.evidence)
        print(json.dumps(res, ensure_ascii=False))
    elif a.action == "group":
        # claims more slots of the same company for this session (finding slots only)
        print(json.dumps(runner.group_members(Slot.parse(a.slot), a.size)))
    elif a.action == "finish-group":
        # --member <run_id>=<slot>=<evidence>, in the order of the prompt
        from fin2.verification import model_policy as mp
        members = [m.split("=") for m in a.member]
        results = runner.finish_group([int(m[0]) for m in members], Path(a.log), a.exit_code)
        for (_, slot, evidence), res in zip(members, results):
            mp.record(runner="verify", task=a.task, key=f"verify:report:{slot}", outcome=res["outcome"], model=a.model,
                      effort=a.effort, log=Path(a.log), evidence=evidence, share=len(members))
        print(json.dumps(results, ensure_ascii=False))
    elif a.action == "budget":
        print(json.dumps(runner.budget_state(), ensure_ascii=False))
    elif a.action == "model":
        from fin2.verification import model_policy as mp
        slot, scope = Slot.parse(a.slot), _scope(a)
        _, why = runner.model_for(slot, scope=scope)
        if scope == "report":
            detail = ops.slot_detail(slot)
        else:
            from fin2.verification import scope_review
            detail = scope_review.slot_detail(scope, slot)
        task = mp.verify_task(why, scope)
        sig = mp.evidence_signature(detail)
        past = mp.history(f"verify:{scope}:{a.slot}", sig)
        forced = a.finding_model if task == "finding" else a.full_model   # VQ_*_MODEL of the runner
        pick = mp.pick(task, past, model=forced)
        pick.update(reason=why, evidence=sig, hold=pick["hold"] or mp.held(past))
        print(json.dumps(pick))
    elif a.action == "fix-model":
        from fin2.verification import model_policy as mp
        task = mp.fix_task(a.kind, origin=a.origin, order_model=a.model or "")
        past = mp.recent_failures(mp.history(a.key), hours=72)     # 72 h = FIX_BLOCK_HOURS of fix_lib.sh
        print(json.dumps(mp.pick(task, past, model=a.model or None) if task else {}))
    elif a.action == "record":
        from fin2.verification import model_policy as mp
        mp.record(runner="fix", task=a.task, key=a.key, outcome=a.outcome, model=a.model, effort=a.effort,
                  log=Path(a.log) if a.log else None, escalated=a.escalated)
    elif a.action == "full-gate":
        print(json.dumps(runner.full_model_gate()))
    elif a.action == "defer":
        # Hand a claimed full-model slot back outside runner.full_model_hours: no run, no penalty.
        # note=None keeps the slot's own note (release() would overwrite it with the text).
        print(json.dumps(runner._release(_scope(a), Slot.parse(a.slot), failed=False), ensure_ascii=False))


# ─────────────────────────────── admin ───────────────────────────────
def cmd_admin(a):
    ops._require("admin")
    if a.action == "apply-schema":
        from collector.db import engine
        from fin2.verification.schema import apply_schema
        apply_schema(engine)
        print("schema applied")
    elif a.action == "init":
        print(_j(ops.init_era(a.era)))
    elif a.action == "init-scope":
        if not a.scope:
            raise SystemExit("--scope note|biz 가 필요하다")
        print(_j(ops.init_scope_era(a.scope, a.era)))
    elif a.action == "import-queue":
        print(_j(ops.import_legacy_queue(dry_run=not a.apply)))
    elif a.action == "expire":
        from fin2.verification import decisions as dz
        print(dz.expire_due())
    elif a.action == "send-unsent":
        from fin2.verification import decisions as dz
        print(dz.send_unsent())
        # The 08:00 digest (~/.claude/notify/morning_digest.sh, outside the repo) calls this command last:
        # the operation report goes out from here, once a day, and must not fail the command.
        from fin2.verification import ops_report
        try:
            print(ops_report.send_morning())
        except Exception as exc:  # noqa: BLE001
            print(f"운영 보고 실패: {type(exc).__name__}: {exc}")
    elif a.action == "audit-sample":
        from collector.db import engine
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT corp_code, fiscal_year, fiscal_period FROM verification.progress
                WHERE status = 'passed'""")).fetchall()
        k = max(1, round(len(rows) * a.pct / 100)) if rows else 0
        for r in random.sample(rows, k):
            print(f"{r[0]}:{r[1]}:{r[2]}")


def cmd_scope(a):
    """note/biz scope: machine pass, status, findings, machine-registered issues."""
    from collector.db import engine
    from fin2.verification import machine_pass_scope as mps
    from fin2.verification import scope_issues as si
    if a.action == "run":
        shard = tuple(int(x) for x in a.shard.split("/")) if a.shard else None
        print(_j(mps.run(a.scope, limit=a.limit, shard=shard)))
    elif a.action == "audit-draw":
        print(_j(mps.audit_draw(a.scope, pct=a.pct, apply=a.apply)))
    elif a.action == "repass":
        shard = tuple(int(x) for x in a.shard.split("/")) if a.shard else None
        print(_j(mps.repass(a.scope, limit=a.limit, shard=shard)))
    elif a.action == "status":
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT p.status, count(*) FROM verification.scope_progress p
                WHERE p.scope = :sc GROUP BY 1 ORDER BY 1"""), {"sc": a.scope}).fetchall()
            v = conn.execute(text("""
                SELECT verdict, count(*) FROM verification.scope_machine_checks
                WHERE scope = :sc GROUP BY 1 ORDER BY 1"""), {"sc": a.scope}).fetchall()
            i = conn.execute(text("""
                SELECT error_type, status, count(*) FROM verification.issues
                WHERE scope = :sc GROUP BY 1, 2 ORDER BY 1, 2"""), {"sc": a.scope}).fetchall()
        print(_j({"slots": dict(rows), "machine_verdicts": dict(v),
                  "issues": [list(r) for r in i]}))
    elif a.action in ("show", "register"):
        if not a.rcept:
            raise SystemExit("--rcept 가 필요하다")
        with engine.connect() as conn:
            r = conn.execute(text("""
                SELECT verdict, counts, findings, tool_version, load_seq
                FROM verification.scope_machine_checks WHERE rcept_no = :r AND scope = :sc"""),
                {"r": a.rcept, "sc": a.scope}).mappings().fetchone()
        if r is None:
            raise SystemExit("기계 대조 결과 없음 — `vq.py scope run` 먼저")
        if a.action == "show":
            print(_j({"verdict": r["verdict"], "counts": r["counts"], "tool": r["tool_version"]}))
            for n, f in enumerate(r["findings"], 1):
                print(n, _j(f))
        else:
            select = [int(x) for x in a.select.split(",")] if a.select else None
            items = si.findings_to_items(a.scope, r["findings"], f"[machine {r['tool_version']}]", select)
            ids = si.register(a.scope, a.rcept, items) if a.apply else []
            print(_j({"items": len(items), "registered": ids, "dry_run": not a.apply}))
    elif a.action == "recheck":
        shard = tuple(int(x) for x in a.shard.split("/")) if a.shard else None
        print(_j(si.recheck(a.scope, dry_run=not a.apply, shard=shard)))
    elif a.action == "retriage":
        shard = tuple(int(x) for x in a.shard.split("/")) if a.shard else None
        print(_j(si.retriage(a.scope, statuses=(a.status,) if a.status else ("reopened", "open"),
                              dry_run=not a.apply, shard=shard,
                              exclude_held=a.exclude_held)))
    elif a.action == "register-all":
        with engine.connect() as conn:
            rcepts = [x[0] for x in conn.execute(text("""
                SELECT mc.rcept_no FROM verification.scope_machine_checks mc
                JOIN verification.scope_progress_filings pf
                  ON pf.scope = mc.scope AND pf.rcept_no = mc.rcept_no
                WHERE mc.scope = :sc AND mc.verdict = 'mismatch' AND pf.status = 'pending'
                  AND mc.load_seq = (SELECT load_seq FROM verification.scope_loads l
                                      WHERE l.rcept_no = mc.rcept_no AND l.scope = mc.scope)
                ORDER BY mc.rcept_no LIMIT :n"""), {"sc": a.scope, "n": a.limit or 1000000}).fetchall()]
        if a.shard:
            si_, sn_ = (int(x) for x in a.shard.split("/"))
            rcepts = [r for r in rcepts if int(r) % sn_ == si_]
        total, filings = 0, 0
        for rc in rcepts:
            with engine.connect() as conn:
                r = conn.execute(text("""SELECT findings, tool_version FROM verification.scope_machine_checks
                                          WHERE rcept_no = :r AND scope = :sc"""),
                                 {"r": rc, "sc": a.scope}).mappings().one()
            items = si.findings_to_items(a.scope, r["findings"], f"[machine {r['tool_version']}]")
            if a.apply:
                total += len(si.register(a.scope, rc, items))
            else:
                total += len(items)
            filings += 1
        print(_j({"filings": filings, "issues": total, "dry_run": not a.apply}))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)

    sp.add_parser("whoami").set_defaults(fn=cmd_whoami)
    x = sp.add_parser("status"); x.add_argument("--json", action="store_true"); x.set_defaults(fn=cmd_status)
    x = sp.add_parser("ops-state", help="운영 상태(읽기 전용): 주석 완료 기준, 러너별 남은 일, 마무리 안 된 배치")
    x.add_argument("--json", action="store_true"); x.set_defaults(fn=cmd_ops_state)
    sp.add_parser("ops-report", help="8시 운영 보고 미리보기(발송 안 함)").set_defaults(fn=cmd_ops_report)

    x = sp.add_parser("next", help="검증: 점유 중 슬롯 재개 또는 다음 슬롯 점유 + 상세/CSV")
    x.add_argument("--no-csv", action="store_true"); x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_next)
    x = sp.add_parser("claim", help="러너용: 슬롯 점유만")
    x.add_argument("--slot"); x.add_argument("--json", action="store_true")
    x.add_argument("--exclude", nargs="*", help="이 슬롯들은 건너뛴다(러너: 시간대 밖 full-model 슬롯)")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"],
                   help="note/biz: 표 scope 모델 검토 슬롯(감사·원문없음·기계오류)")
    x.set_defaults(fn=cmd_claim)
    x = sp.add_parser("show"); x.add_argument("slot", nargs="?")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.add_argument("--no-csv", action="store_true"); x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_show)
    x = sp.add_parser("stale-tabs", help="러너: 열린 DART 탭 접수번호 중 닫아도 되는 것(점유 중 아닌 캠페인 필링)")
    x.add_argument("rcepts", nargs="*"); x.set_defaults(fn=cmd_stale_tabs)
    x = sp.add_parser("rcepts", help="슬롯의 접수번호 목록(러너의 탭 정리용)")
    x.add_argument("slot"); x.set_defaults(fn=cmd_rcepts)
    x = sp.add_parser("pass"); x.add_argument("--rcept", required=True)
    x.add_argument("--verified-scopes", default="", help="report 전용(note/biz 는 생략)")
    x.add_argument("--note"); x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.set_defaults(fn=cmd_pass)
    x = sp.add_parser("skip"); x.add_argument("--rcept", required=True)
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.add_argument("--note", required=True); x.set_defaults(fn=cmd_skip)
    x = sp.add_parser("issue"); isp = x.add_subparsers(dest="sub", required=True)
    y = isp.add_parser("add"); y.add_argument("--rcept", required=True); y.add_argument("--json-file")
    y.add_argument("--items", help="note/biz: 이슈 항목 JSON 배열 문자열(모델 세션은 파일을 쓸 수 없다)")
    y.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    for f in ops._ISSUE_FIELDS:
        y.add_argument("--" + f.replace("_", "-"), dest=f)
    y.set_defaults(fn=cmd_issue_add)
    x = sp.add_parser("done"); x.add_argument("--slot"); x.add_argument("--json", action="store_true")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.set_defaults(fn=cmd_done)
    x = sp.add_parser("recheck"); x.add_argument("slot", nargs="?"); x.set_defaults(fn=cmd_recheck)
    x = sp.add_parser("withdraw-released",
                      help="검증(러너 자동): 수정쪽이 --verdict no_fix 로 반려한 이슈를 withdraw")
    x.add_argument("--dry-run", action="store_true")
    x.add_argument("--ids", help="쉼표구분 issue_id — --verdict 도입 전(태그 없는) 반려 중 no_fix 결론인 것")
    x.add_argument("--json", action="store_true"); x.set_defaults(fn=cmd_withdraw_released)
    x = sp.add_parser("identity", help="항등식 계산: --terms '기초;변동1;변동2' --total 기말 --unit 원 (닫힘·허용오차를 도구가 계산)")
    x.add_argument("--terms", required=True, help="원 단위가 아니라 원문에 인쇄된 숫자 그대로, ';' 구분(괄호·△ 는 음수)")
    x.add_argument("--total", required=True); x.add_argument("--unit", required=True)
    x.add_argument("--eps-unit", default="1", help="--unit 주당 일 때 인쇄된 마지막 자리(예: 0.01)")
    x.set_defaults(fn=cmd_identity)
    for name, fn in (("close", cmd_close), ("reopen", cmd_reopen), ("withdraw", cmd_withdraw)):
        x = sp.add_parser(name); x.add_argument("issue_id", type=int)
        x.add_argument("--evidence", required=True); x.set_defaults(fn=fn)

    x = sp.add_parser("fix-queue"); x.add_argument("--json", action="store_true")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.set_defaults(fn=cmd_fix_queue)
    x = sp.add_parser("issues"); x.add_argument("--type", required=True)
    x.add_argument("--held", action="store_true", help="defer 반려·동결로 보류된 이슈만 본다")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.set_defaults(fn=cmd_issues)
    x = sp.add_parser("batch"); bsp = x.add_subparsers(dest="sub", required=True)
    y = bsp.add_parser("new"); y.add_argument("--type", required=True); y.add_argument("--title", required=True)
    y.add_argument("--rule"); y.add_argument("--issues", help="쉼표구분 issue_id(생략=그 유형의 미배정 전부)")
    y.add_argument("--issues-file", help="--issues 대신 issue_id 목록 파일(쉼표/공백 구분)")
    y.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    y.set_defaults(fn=cmd_batch_new)
    y = bsp.add_parser("add-targets"); y.add_argument("batch_id", type=int)
    y.add_argument("--rcept-file", required=True); y.set_defaults(fn=cmd_batch_add)
    y = bsp.add_parser("reload"); y.add_argument("batch_id", type=int); y.add_argument("--limit", type=int)
    y.add_argument("--shard", help="i/n — n 개 프로세스로 나눠 재적재할 때 이 프로세스 몫")
    y.add_argument("--sd", action="store_true",
                    help="XML 을 NAS(raw_report 심링크) 대신 SD 미러(/Volumes/dart_data/raw_report)에서 읽는다"
                         "(파일이 SD 에 없으면 자동으로 NAS 로 폴백)")
    y.set_defaults(fn=cmd_batch_reload)
    y = bsp.add_parser("status", help="배치 하나의 상태·재적재 결과(scope 무관, JSON)")
    y.add_argument("batch_id", type=int); y.set_defaults(fn=cmd_batch_status)
    y = bsp.add_parser("mark-fixed"); y.add_argument("batch_id", type=int)
    y.add_argument("--exclude", help="쉼표구분 issue_id — 고치지 않은(주차) 이슈. fixed 대신 open 으로 되돌린다")
    y.add_argument("--exclude-file", help="--exclude 대신 issue_id 목록 파일(쉼표/공백 구분)")
    y.add_argument("--note", help="--exclude 이슈를 되돌리는 사유(evidence 에 남음)")
    y.add_argument("--verdict", choices=["no_fix", "defer"],
                   help="--exclude 필수: no_fix=지금 DB 가 정답(수정 판정표 F0~F8; verify 러너가 자동 withdraw, "
                        "같은 셀 재등록 차단) / defer=DB 가 틀렸거나 판단 보류(fix-queue·batch new 에서 빠지고 "
                        "'보류' 건수로만 보임, 목록은 issues --held)")
    y.add_argument("--release-only", action="store_true",
                   help="--exclude 이슈만 반려하고 나머지 fixing 이슈는 그대로 둔다(판정이 섞인 배치: "
                        "먼저 한 판정을 --release-only 로, 그다음 다른 판정을 일반 호출로)")
    y.set_defaults(fn=cmd_batch_mark_fixed)
    y = bsp.add_parser("set"); y.add_argument("batch_id", type=int)
    y.add_argument("--status", choices=["open", "waiting_decision", "reloading", "done", "abandoned"])
    y.add_argument("--rule"); y.add_argument("--note"); y.set_defaults(fn=cmd_batch_set)

    sp.add_parser("source-check", help="원문 저장소(NAS) 접근 확인 — 안 되면 종료코드 1").set_defaults(
        fn=cmd_source_check)

    x = sp.add_parser("ask", help="수정: 사용자 판단 요청(텔레그램 버튼)")
    x.add_argument("--category", required=True); x.add_argument("--question", required=True)
    x.add_argument("--option", action="append", required=True, help="KEY:라벨:결과 (2~4회)")
    x.add_argument("--recommend", required=True); x.add_argument("--key", help="중복 억제 키")
    x.add_argument("--batch", type=int); x.add_argument("--issue", type=int)
    x.add_argument("--expires-hours", type=int, default=24)
    x.add_argument("--no-default", action="store_true", help="만료 시 권장안 자동 적용 안 함")
    x.set_defaults(fn=cmd_ask)
    x = sp.add_parser("decision"); x.add_argument("action", choices=["list", "wait", "answer", "cancel"])
    x.add_argument("id", type=int, nargs="?"); x.add_argument("key", nargs="?")
    x.add_argument("--text"); x.add_argument("--timeout", type=int, default=540)
    x.set_defaults(fn=cmd_decision)

    x = sp.add_parser("machine", help="기계 대조: 슬롯을 점유해 원문 XML 과 자동 대조(모델 없음)")
    x.add_argument("action", choices=["run", "try", "gate", "issues-json", "recheck", "repass", "restamp"])
    x.add_argument("--kinds", help="issues-json: 쉼표구분 발견 종류(그 종류 전부)")
    x.add_argument("--findings", help="issues-json: show 의 발견 번호(쉼표구분) — 그 발견만 이슈로")
    x.add_argument("--out", help="issues-json: 저장할 JSON 경로")
    x.add_argument("--limit", type=int); x.add_argument("--rcept", nargs="*")
    x.add_argument("--value", choices=["on", "off"])
    x.add_argument("--mismatch", action="store_true", help="restamp: 옛 도구버전의 mismatch(passed 필링)를 재대조해 clean 이면 기록 교체")
    x.set_defaults(fn=cmd_machine)
    x = sp.add_parser("runner"); x.add_argument("action", choices=["start", "finish", "budget", "model",
                                                           "full-gate", "defer", "fix-model", "record",
                                                           "group", "finish-group"])
    x.add_argument("--size", type=int, default=1, help="group: 한 세션이 맡을 슬롯 수(먼저 점유한 슬롯 포함)")
    x.add_argument("--member", action="append", default=[], help="finish-group: <run_id>=<슬롯>=<evidence>")
    x.add_argument("--finding-model"); x.add_argument("--full-model")
    x.add_argument("--slot"); x.add_argument("--model"); x.add_argument("--run-id", type=int)
    x.add_argument("--log"); x.add_argument("--exit-code", type=int)
    # model policy and cost records (scripts/runner_models.json, fin2/verification/model_policy.py)
    x.add_argument("--task"); x.add_argument("--effort"); x.add_argument("--evidence")
    x.add_argument("--escalated", action="store_true")
    x.add_argument("--kind", help="fix-model: order|answered|close|finish|new")
    x.add_argument("--origin", default=""); x.add_argument("--key"); x.add_argument("--outcome")
    x.add_argument("--scope", default="report", choices=["report", "note", "biz"])
    x.set_defaults(fn=cmd_runner)

    x = sp.add_parser("scope", help="note/biz scope: 기계 대조·상태·이슈 등록(설계 verification_note_biz_expansion)")
    x.add_argument("action", choices=["run", "status", "show", "register", "register-all", "recheck", "retriage", "repass", "audit-draw"])
    x.add_argument("--scope", required=True, choices=["note", "biz"])
    x.add_argument("--pct", type=float, help="audit-draw: 추첨 비율 %%(기본 kv machine.audit_pct)")
    x.add_argument("--rcept"); x.add_argument("--limit", type=int)
    x.add_argument("--shard", help="i/n — 접수번호 % n == i 인 것만")
    x.add_argument("--select", help="register: show 의 발견 번호(쉼표)")
    x.add_argument("--apply", action="store_true", help="register*/recheck: 실제 반영(기본은 미리보기)")
    x.add_argument("--status", choices=["open", "reopened"], help="retriage: 이 상태의 이슈만(기본 둘 다)")
    x.add_argument("--exclude-held", action="store_true", help="retriage: 보류(defer·동결) 이슈는 닫지 않는다")
    x.set_defaults(fn=cmd_scope)

    x = sp.add_parser("admin")
    x.add_argument("action", choices=["apply-schema", "init", "init-scope", "import-queue", "expire",
                                      "send-unsent", "audit-sample"])
    x.add_argument("--era", default="2015+"); x.add_argument("--apply", action="store_true")
    x.add_argument("--scope", choices=["note", "biz"], help="init-scope: table scope to initialise")
    x.add_argument("--pct", type=float, default=2.0)
    x.set_defaults(fn=cmd_admin)
    return p


def cmd_machine(a):
    if a.action == "run":
        from fin2.verification import machine_pass
        print(_j(machine_pass.run(limit=a.limit)))
    elif a.action == "repass":
        # admin: machine re-comparison of filings passed before the machine (legacy/model)
        from fin2.verification import machine_pass
        print(_j(machine_pass.repass(limit=a.limit)))
    elif a.action == "restamp":
        # admin: store the machine check of the current load for filings whose check is stale
        from fin2.verification import machine_pass
        print(_j(machine_pass.restamp(limit=a.limit, mismatch=a.mismatch)))
    elif a.action == "recheck":
        # the machine's own fixed issues: close/reopen by comparing the reloaded filing
        from fin2.verification import machine_pass
        print(_j(machine_pass.recheck(limit=a.limit)))
    elif a.action == "try":
        # read-only: compare given rcepts and print findings, nothing is stored
        from collector.db import engine
        from fin2.verification import machine_compare as mc
        from fin2.verification import machine_pass
        with engine.connect() as conn:
            for r in a.rcept or []:
                path = machine_pass._source_path(conn, r)
                res = mc.compare_filing(conn, r, path) if path else None
                print(r, _j(res.summary()) if res else "원문 XML 없음")
                for x in (res.findings if res else [])[:40]:
                    print("   ", json.dumps(x, ensure_ascii=False, default=str)[:300])
    elif a.action == "issues-json":
        # machine findings of one filing -> issue items for `vq.py issue add --json-file`
        from collector.db import engine
        from fin2.verification import machine_pass
        if not a.rcept or len(a.rcept) != 1 or not a.out:
            raise VqError("issues-json 은 --rcept <접수번호 1개> --out <파일> 이 필요하다")
        with engine.connect() as conn:
            row = conn.execute(text("SELECT findings FROM verification.machine_checks WHERE rcept_no = :r"),
                               {"r": a.rcept[0]}).fetchone()
        if row is None:
            raise VqError(f"{a.rcept[0]} 의 기계 판정이 없다")
        if bool(a.kinds) == bool(a.findings):
            raise VqError("issues-json 은 --findings <발견 번호,...> 또는 --kinds <종류,...> 중 하나만 준다")
        if a.findings:
            try:
                sel = sorted({int(x) for x in a.findings.split(",") if x.strip()})
            except ValueError:
                raise VqError("--findings 는 `show` 의 발견 번호(쉼표 구분 정수)다")
            bad = [n for n in sel if not 1 <= n <= len(row[0] or [])]
            if bad:
                raise VqError(f"발견 번호 {bad} 가 없다(이 필링 발견 1~{len(row[0] or [])})")
            items = machine_pass.findings_to_issues(row[0], select=sel, prefix=machine_pass.CONFIRMED_PREFIX)
            skipped = [n for n in sel if row[0][n - 1]["kind"] in ("sce_identity", "sce_arith", "sign_omitted")
                       and not row[0][n - 1].get("src_broken")]
            if skipped:
                print(f"★발견 {skipped} 은 원문 숫자로는 닫히는 항등식(I2)이라 source_defect 를 만들지 않았다")
        else:
            kinds = tuple(k.strip() for k in a.kinds.split(","))
            items = machine_pass.findings_to_issues(row[0], kinds, prefix=machine_pass.CONFIRMED_PREFIX)
        Path(a.out).write_text(json.dumps(items, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        by = {}
        for i in items:
            by[i["error_type"]] = by.get(i["error_type"], 0) + 1
        print(f"이슈 {len(items)}건 → {a.out} {by}  (등록: vq.py issue add --rcept {a.rcept[0]} --json-file {a.out})")
    elif a.action == "gate":
        _require_admin_or_verify()
        from collector.db import engine
        with engine.begin() as conn:
            if a.value:
                conn.execute(text("""
                    INSERT INTO verification.kv (key, value, updated_at) VALUES ('machine.gate', :v, now())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"""),
                             {"v": a.value})
            print(f"machine.gate = {ops.machine_gate_on(conn) and 'on' or 'off'}")


def _require_admin_or_verify():
    if ops.role() not in ("admin", "verify"):
        raise VqError("machine gate 는 admin/verify 역할만 바꿀 수 있다")


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        a.fn(a)
    except VqError as exc:
        print(f"거부: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
