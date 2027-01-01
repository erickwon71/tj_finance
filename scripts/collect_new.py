"""신규 공시 수집·DB화 (헤드리스) — 수집 페이지와 동일 흐름의 CLI 판.

실행일 기준 최근 N일 정기공시 탐지 → sync_filings(force) → 다운로드 → 파싱(extract/reconcile)
→ 계층3 표준화(std_financials_v3). 수동 실행하거나 cron/launchd 로 매일 예약할 수 있다.

★2026-08-30(Phase 2, std_v3_daily_wiring_plan_2026-08-30.md D1-b) — 표준화 소비계층을
std_v2 → std_v3 로 전환했다. `process_corp`가 도는 std_v2의 standardize/quarterly/
calendar stage는 더 이상 돌지 않는다(④-6 `_sync_std_v3`가 std_financials_v3를 대신
채움). 이산분기·달력정규화는 v3에 대응 개념이 없어 이 시점 이후의 신규 기간에 한해
중단됐다 — §8 재구현 트랙 전까지의 공백(현재 뷰·스크리너 미사용이라 즉각 영향 없음,
정보 손실도 아님 — v3는 report_lines 에서 언제든 재생성 가능).
★2026-09-02(calendar_v3_migration_scoping_2026-09-02.md) — 위 공백을 ④-7
`_sync_calendar_v3`가 메운다. `fin2.standardize.calendar_v3.calendarize_corp_v3`가
std_financials_v3(그날 ④-6이 갱신한 corp)를 소스로 이산분기를 메모리에서만 계산해
`std_financials_calendar`에 직접 upsert(중간 DB 저장 없음) — 이산분기 자체는 여전히
DB에 없다(의도적, §1-1). 데일리 재개(신규 기간)는 이 시점부터 다시 채워진다.
★2026-08-30(valuation_daily_blockers_da_netdebt_design_2026-08-30.md §5 순서1) —
`_sync_cf_da`가 독자적으로 std_v2를 재계산하던 잔여 경로도 제거했다. std_v2 쓰기는
이제 전무하다.
★2026-09-01(fact_v2 GC 트랙 Track 1/2, factv2_sync_scripts_migration_design_2026-09-01.md) —
`_sync_cf_da`가 부르던 cf_da_sync(fact_v2 D&A 복원)는 죽은 쓰기였음이 밝혀져 은퇴,
expense_nature_sync 는 fact_v2 대신 extended_facts_v3 에 적재하도록 전환. fact_v2
쓰기는 이제 이 파일 경로에 없다(추출 파이프라인 본체의 fact_v2 쓰기는 별개, §4-4 소관).

④ 파싱·표준화: ★2026-10-03 기업당 extract/reconcile 워커(+`--timeout`)는 은퇴했다 —
fact_v2 DROP(2026-09-01) 후 그 워커가 전 기업 실패해 계층2·std_v3 가 통째로 건너뛰어졌다
(`_standardize_with_timeout` docstring 참고). 파싱은 `_sync_layer2_lines` 가 메인
프로세스에서 한다. `--timeout` 은 호환용으로 받기만 한다.

실행:
  .venv/bin/python scripts/collect_new.py [--days 7] [--timeout 300]
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger


def _standardize_with_timeout(affected: list[str], timeout: int) -> dict:
    """④ 입력 정리 — 이 경로의 extract/reconcile worker 는 은퇴했다(2026-10-03).

    ★2026-10-03 — 종전 worker(`process_corp(stages=("extract","reconcile"))`)는 fact_v2
    쓰기(`fin2/extract/xbrl.py::store_facts`)를 불렀는데, 2026-09-01 fact_v2 DROP 이후 그
    경로는 RuntimeError 로 막혀 **모든 기업이 실패**(9/4 오류 12/12, 9/7 1/1)했고,
    그 결과 `ok_corps` 가 비어 계층2 전사·std_v3·달력이 전부 건너뛰어졌다. fact_v2 가
    사라졌으므로 extract/reconcile 은 할 일이 없다 — 계층2(`_sync_layer2_lines`)와
    std_v3(`_sync_std_v3`)가 `report_lines` 를 직접 채운다.
    그래서 대상 기업을 그대로 `ok_corps` 로 넘긴다. 기업당 파싱은 `_sync_layer2_lines`
    (메인 프로세스, NAS I/O 도 여기서만)가 수행하므로 worker/타임아웃은 더 필요 없다.
    `timeout` 인자는 plist·런북 호환을 위해 받기만 하고 무시한다.
    """
    return {"e_facts": 0, "errors": 0, "timeout": 0, "ok_corps": list(affected)}


def _run_standardize_batches(affected: list[str], timeout: int, batch_size: int = 50) -> dict:
    """④ 추출·정합화(extract/reconcile) → D&A → 계층2(xml) → 주식수전사를 배치 단위
    (기본 50개사)로 묶어 배치마다 즉시 완결시킨다(P1-2,
    docs/plans/handoff_next_session_2026-08-19.md §5).

    ★2026-08-30(Phase 2, std_v3_daily_wiring_plan_2026-08-30.md D1-b) — std_v2
    표준화 stage 는 `_worker`(`process_corp`)에서 뺐다(④-6 `_sync_std_v3`가 std_v3를
    대신 채움). 함수명·docstring의 "std_v2 표준화"는 그 이전 관례명일 뿐 지금은
    extract/reconcile만 돈다.

    ★2026-09-01(위 단락 정정, fact_v2 GC 트랙) — 위 std_v2 재표준화 언급은 낡았다.
    `cf_da_sync.sync_cf_da`/`expense_nature_sync.sync_expense_nature`의 std_v2
    재표준화 호출은 2026-08-30에 이미 제거됐고(각 모듈 docstring), `_TARGET_SQL`도
    같은 날 std_financials_v3 SELECT로 전환됐다. 그리고 오늘(factv2_sync_scripts_
    migration_design_2026-09-01.md, Track 2 은퇴 결정) `_sync_cf_da`가 `cf_da_sync`
    호출 자체를 그만뒀다 — 이제 `expense_nature_sync.sync_expense_nature`만 남아
    `std_financials_v3.depreciation IS NULL`인 corp을 타겟으로 note.employee_benefits/
    note.raw_materials_used를 extended_facts_v3에 적재한다(std_v2/v3 재표준화 없음,
    단순 부가 데이터 추출).

    Why(배치 자체의 이유): previously these downstream steps ran once, after the *entire*
    affected list finished. If the process was killed mid-run, corps that already
    committed were left with layer2 permanently missing — `needs_standardize_corps()`
    treats std_v3 presence as "done"(D0), so a rerun never reselects them (actually
    observed 2026-08-18 with the old std_v2 셀렉터: 374 corps stuck at report_lines=0).
    Batching bounds the loss to one batch instead of the whole run, and each batch is
    fully durable once logged.

    batch_size=50 ≈ 37min/batch at the measured 44.4s/corp(당시 std_v2 표준화 포함 기준 —
    Phase 2로 그 stage를 뺐으니 실제로는 더 빠르다). Ordinary daily runs (tens of corps)
    fit in a single batch, so this is a no-op in practice for the common case.
    """
    agg = {"e_facts": 0, "errors": 0, "timeout": 0, "ok_corps": []}
    if not affected:
        return agg
    total_batches = -(-len(affected) // batch_size)
    for i in range(0, len(affected), batch_size):
        batch = affected[i:i + batch_size]
        r = _standardize_with_timeout(batch, timeout)
        for k in ("e_facts", "errors", "timeout"):
            agg[k] += r.get(k, 0)
        ok = r.get("ok_corps") or []
        agg["ok_corps"].extend(ok)
        _sync_cf_da(ok)
        _sync_layer2_lines(ok)
        _sync_attached_notes(ok)                  # R435: ④-3b — the notes the body sends to an attached report
        _report_unit_self_contradiction(ok)
        _sync_shares_transcribe(ok)
        logger.info(f"[collect]   배치 {i // batch_size + 1}/{total_batches} 완결 — "
                    f"{len(ok)}개사 layer2+주식수 반영")
    return agg


# R346-b: Gate B results whose input changed since the audit. Deleting them makes
# audit_corp(recheck=False) audit exactly those again; rows / filings without a result (new periods,
# new filings) are audited anyway.
# - face_audit checks a std_financials_v3 row against the source document: stale when the row's
#   fingerprint (gateb_audit.INPUT_FP_EXPR, stamped after each audit) differs — covers layer-3 rule
#   changes, corrections, a different canonical filing and reloads — or the reader version changed.
# - face_line_audit checks printed layer-2 lines of one filing: they change only when the filing is
#   reloaded (report_tables.parsed_at > checked_at, both UTC) — or the reader version changed.
def _gateb_stale_face_sql(fp_expr: str) -> str:
    return f"""
    DELETE FROM face_audit fa
    USING std_financials_v3 s
    WHERE fa.corp_code = :c AND s.corp_code = :c AND fa.source_version = 'v3'
      AND s.fiscal_year = fa.fiscal_year AND s.fiscal_period = fa.fiscal_period
      AND s.statement_type = fa.statement_type AND s.fiscal_year >= :fy
      AND (fa.input_fp IS DISTINCT FROM {fp_expr} OR fa.reader_version IS DISTINCT FROM :rv)
"""


_GATEB_STALE_LINE_SQL = """
    DELETE FROM face_line_audit fl
    WHERE fl.corp_code = :c
      AND (fl.reader_version IS DISTINCT FROM :rv
           OR EXISTS (SELECT 1 FROM report_tables rt
                      WHERE rt.rcept_no = fl.rcept_no AND rt.parsed_at > fl.checked_at))
"""


def run_dq_gate(corps: list[str], fy_min: int = 2015, full: bool = False) -> dict:
    """I2 · 수집시 DQ 게이트 — 수집된 기업에 Gate B(보고서==DB) 재감사 + 항등식(DQ) 집계.

    ★2026-11-19 증분 재감사(R346·R346-b, 사용자 결정): full=False 면 입력이 바뀐 결과만 지우고
    recheck=False 로 재감사한다 — 면 감사는 std 행 지문(`input_fp`)이나 판독기 버전이 바뀐 행,
    라인 감사는 다시 적재된 filing 이나 판독기 버전이 바뀐 것. 11-17 실행에서 Gate B 가 1,276개사
    2015+ 전체 이력을 매일 재감사해 23.7시간(회사당 67초) 걸렸다. 지문이 계층3 규칙 변경·보정·
    원천 filing 변경까지 잡으므로 주간 전체 재감사는 두지 않는다. full=True(`--verify-full`)는
    예전처럼 전부 재감사한다.

    기존 검증 자산 재사용: `gateb_audit.audit_corp`(Phase A 면표 + Phase B 라인, 내부 커밋) +
    `verify_corp_sequential.rollup_corp`(→ corp_verify_status upsert). 표준화가 std_v3 에 이미 반영한
    항등식 위반은 data_quality>=3 로 집계(★2026-08-30 v2→v3 전환, D1). fail_a(확정 불일치)·
    line value_diff·DQ3 를 반환한다.
    """
    from collections import Counter
    from types import SimpleNamespace

    from sqlalchemy import text

    from collector.db import get_session
    import gateb_audit                         # scripts/ 는 실행 시 sys.path[0]
    import verify_corp_sequential as vcs

    vcs.ensure_tables()
    names: dict[str, str] = {}
    with get_session() as s:
        for cc, nm in s.execute(text(
                "SELECT corp_code, corp_name FROM corporations WHERE corp_code = ANY(:cs)"),
                {"cs": corps}).fetchall():
            names[cc] = nm

    summ = {"corps": 0, "gb_fail_a": 0, "line_value_diff": 0, "dq3": 0,
            "new_gb_fail_a": 0, "new_line_value_diff": 0, "fail_corps": []}
    for corp in corps:
        gb_args = SimpleNamespace(
            corp=corp, corp_file=None, corps=None, sample=None, seed=42,
            fy_min=fy_min, fy_max=2100, recheck=full, no_commit=False, line_audit=True,
            # gateb_audit.audit_corp() 는 args.source 를 첫 줄부터 참조한다(scripts/gateb_audit.py:119).
            # 이 필드가 없어 --download-only 를 벗기는 순간 AttributeError 로 즉사하는 배선
            # 누락이었다(docs/plans/gateb_view_source_version_join_fix_design_2026-08-17.md §1-C
            # ⑤). ★2026-08-30 "v2"→"v3" 전환(std_v3_daily_wiring_plan_2026-08-30.md D1):
            # 예전엔 이 파이프라인이 std_financials_v3 를 안 만들었다 — 별도 수동 배치
            # (`scripts/build_std_v3.py`)만 채웠고, source="v3" 로 두면 방금 수집한 신규
            # 기간이 std_v3 에 아직 없어 감사 대상 0건인 채로 "이상없음"을 반환하는
            # 위양성 그린(false-green) 게이트가 됐다. 이제 위 ④-6(`_sync_std_v3`)가 이
            # 함수 호출 **전에** 같은 실행 안에서 std_v3 를 채우므로 그 함정이 없다 —
            # 남은 방어선은 ④-6 자체가 실패한 corp 을 `_verify_and_log`가 `agg["std_v3_failed"]`
            # 로 넘겨받아 감사 결과와 무관하게 명시적 실패로 승격시키는 것(아래 dq3 쿼리도
            # 이제 std_financials_v3 를 직접 읽는다).
            source="v3")
        gb_agg = {"status": Counter(), "gate": Counter(),
                  "fld_pass": 0, "fld_fail": 0, "fail_rows": [], "errors": 0}
        try:
            with get_session() as s:
                # 이 corp의 "어제까지" 누적치 — rollup_corp() 이 곧 덮어쓸 corp_verify_status
                # 행을 먼저 읽어둔다. Phase B 4-6(2026-09-01): 이 함수의 fail_a/line_value_diff
                # 는 corp 의 fy_min(2015)~오늘 **전체 이력**을 매번 재집계한 절대치라 R-트랙
                # 잔존 배경잡음(예: fx_declared 리더 오독 등, docs/plans/
                # gateb_phaseb_line_audit_v3_migration_design_2026-09-01.md §7)이 있는 corp은
                # 그 corp이 오늘 새 공시를 낼 때마다 매번 다시 loud error 로 발화했다
                # ("데일리 알림 100% 상시발화", [[gateb-phaseb-line-audit-migration-phase0-1-
                # 2026-09-01]]). 절대치는 그대로 두고(가시성 유지), **알림 판단만** "어제
                # 대비 신규 증가분"으로 바꾼다 — 알려진 잔존 문제는 delta=0 이라 조용해지고,
                # 오늘 새로 생긴 진짜 문제만 delta>0 로 잡힌다.
                prev = s.execute(text(
                    "SELECT gb_fail_a, line_value_diff FROM corp_verify_status "
                    "WHERE corp_code=:c"), {"c": corp}).one_or_none()
                prev_fail_a, prev_vd = (prev.gb_fail_a, prev.line_value_diff) if prev else (0, 0)
                if not full:
                    rv = gateb_audit.READER_VERSION
                    s.execute(text(_gateb_stale_face_sql(gateb_audit.INPUT_FP_EXPR)),
                              {"c": corp, "fy": fy_min, "rv": rv})
                    s.execute(text(_GATEB_STALE_LINE_SQL), {"c": corp, "rv": rv})
                    s.commit()
            with get_session() as s:
                gateb_audit.audit_corp(s, corp, gb_args, gb_agg)
            with get_session() as s:
                vals = vcs.rollup_corp(s, corp, names.get(corp, "?"), stage="audited")
                dq3 = s.execute(text(
                    "SELECT count(*) FROM std_financials_v3 WHERE corp_code=:c "
                    "AND fiscal_year >= :fy "       # same range as the Gate B recheck; pre-2015 DQ3 is old noise
                    "AND COALESCE(data_quality,1) >= 3"),
                    {"c": corp, "fy": fy_min}).scalar() or 0
                s.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[verify]   {corp} 검사 실패: {type(exc).__name__}: {exc}")
            continue
        vd = vals.get("line_value_diff", 0) or 0
        new_fail_a = max(0, vals["gb_fail_a"] - (prev_fail_a or 0))
        new_vd = max(0, vd - (prev_vd or 0))
        summ["corps"] += 1
        summ["gb_fail_a"] += vals["gb_fail_a"]
        summ["line_value_diff"] += vd
        summ["dq3"] += dq3
        summ["new_gb_fail_a"] += new_fail_a
        summ["new_line_value_diff"] += new_vd
        if new_fail_a or new_vd or dq3:
            summ["fail_corps"].append((corp, vals["gb_fail_a"], vd, dq3, new_fail_a, new_vd))
    return summ


def _resolve_window(days_arg: str, mode: str) -> tuple[int, str]:
    """조회 창 결정. `--days auto` 면 마지막 성공 실행 이후를 자동으로 다시 훑는다.

    `--days 3` 고정이 2026-07 의 21일 공백을 만든 직접 원인이다. 3일 넘는 장애가 나면
    그 사이 공시가 **영구 누락**되고 아무도 모른다. 워터마크(pipeline_runs)를 두면
    며칠 멈춰 있었어도 다음 실행이 그 구간을 자동으로 회수한다.

    반환: (days, 설명)
    """
    if days_arg != "auto":
        return int(days_arg), f"고정 {days_arg}일"

    from sqlalchemy import text
    from collector.db import get_session

    try:
        with get_session() as s:
            last = s.execute(text(
                "SELECT max(window_end) FROM pipeline_runs "
                "WHERE mode = :m AND status = 'success'"), {"m": mode}).scalar()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] 워터마크 조회 실패({exc}) — 기본 7일로 진행")
        return 7, "워터마크 실패 → 기본 7일"

    if last is None:
        return 7, "이전 성공 이력 없음 → 기본 7일"

    # 3일 겹침 = DART 반영 지연 대비(수집은 rcept_no 단위 멱등이라 중복 무해).
    # 90일 상한 = 장기 중단 시 DART 쿼터 폭주 방지. 그보다 긴 공백은 수동 백필.
    days = (date.today() - last).days + 3
    if days > 90:
        logger.warning(f"[collect] 마지막 성공 {last} — 공백 {days}일이 상한(90) 초과. "
                       f"90일만 훑는다. 나머지는 수동 백필 필요")
        return 90, f"공백 {days}일 → 90일로 절단"
    return max(days, 3), f"마지막 성공 {last} 기준 자동 {days}일"


# The run this process opened and has not closed yet (R350) — closed by _finish_run, or by the
# __main__ guard as failed/killed when the process ends some other way.
_OPEN_RUN: dict = {"id": None}


def _pid_is_daily(pid) -> bool:
    """True if `pid` is a live collect_new.py process (guards against pid reuse)."""
    import subprocess
    try:
        out = subprocess.run(["ps", "-p", str(int(pid)), "-o", "command="],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:  # noqa: BLE001
        return False
    return "collect_new.py" in out


def _abandon_stale_runs(session) -> int:
    """R350: mark earlier 'running' rows whose process is gone as 'abandoned'.

    Before R350 a killed or crashed daily left its row 'running' forever (id 60, 2026-11-16), so
    readers could not tell a live run from a dead one. Rows without a recorded pid predate R350
    and are abandoned too unless a daily process is alive right now."""
    import json
    from sqlalchemy import text
    import os
    import subprocess
    rows = session.execute(text(
        "SELECT id, summary->>'pid' AS pid FROM pipeline_runs WHERE status = 'running'")).fetchall()
    if not rows:
        return 0
    try:
        pids = subprocess.run(["pgrep", "-f", "collect_new.py"], capture_output=True, text=True,
                              timeout=5).stdout.split()
    except Exception:  # noqa: BLE001
        return 0  # cannot tell — leave the rows alone
    other_daily_alive = any(int(p) != os.getpid() for p in pids if p.isdigit())
    n = 0
    for r in rows:
        if r.pid is not None and _pid_is_daily(r.pid):
            continue
        if r.pid is None and other_daily_alive:
            continue  # pre-R350 row, a daily without a recorded pid may still own it
        session.execute(text("""
            UPDATE pipeline_runs SET status = 'abandoned',
                   summary = coalesce(summary, '{}'::jsonb) || CAST(:sm AS jsonb)
            WHERE id = :id AND status = 'running'
        """), {"id": r.id, "sm": json.dumps({"abandoned_at": str(date.today()),
                                               "reason": "process not running"})})
        n += 1
    return n


def _start_run(mode: str, days: int) -> int | None:
    """pipeline_runs 에 실행 시작을 기록하고 id 반환. R350: pid 를 남기고 죽은 이전 실행을 정리."""
    import json
    import os
    from sqlalchemy import text
    from collector.db import get_session
    try:
        with get_session() as s:
            stale = _abandon_stale_runs(s)
            if stale:
                logger.warning(f"[collect] 끝나지 않은 이전 실행 {stale}건 → abandoned")
            rid = s.execute(text("""
                INSERT INTO pipeline_runs (mode, status, window_bgn, window_end, summary)
                VALUES (:m, 'running', :bgn, :end, CAST(:sm AS jsonb)) RETURNING id
            """), {"m": mode, "bgn": date.today() - timedelta(days=days),
                   "end": date.today(), "sm": json.dumps({"pid": os.getpid()})}).scalar()
            s.commit()
            _OPEN_RUN["id"] = rid
            return rid
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] 실행 이력 기록 실패(비치명적): {exc}")
        return None


def _finish_run(run_id: int | None, status: str, summary: dict) -> None:
    """실행 종료 기록. status='success' 여야 다음 실행의 워터마크가 전진한다."""
    if run_id is None:
        return
    import json
    import os

    from sqlalchemy import text
    from collector.db import get_session
    try:
        with get_session() as s:
            s.execute(text("""
                UPDATE pipeline_runs SET finished_at = now(), status = :st, summary = :sm
                WHERE id = :id
            """), {"id": run_id, "st": status,
                   "sm": json.dumps({"pid": os.getpid(), **summary}, default=str)})
            s.commit()
        if _OPEN_RUN["id"] == run_id:
            _OPEN_RUN["id"] = None
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] 실행 이력 갱신 실패(비치명적): {exc}")


def _audit_completeness(days: int) -> dict:
    """⑦ 수집 완전성 감사 — DART 목록 대비 미탐지·미다운로드가 0인지.

    이것이 있었다면 2026-07-17 의 다운로드 13건 전건 실패가 당일 드러났다.
    추가로 `status='completed'` 인데 파일이 실재하지 않는 건을 찾아 `pending` 으로 되돌린다
    (큐 조건이 pending|failed 뿐이라 한 번 completed 가 되면 파일이 사라져도 재수집되지 않는다).
    """
    from sqlalchemy import text
    from collector.db import get_session

    summary = {"missing_filing": 0, "not_downloaded": 0, "vanished_files": 0}

    # ① DART 대조
    try:
        import subprocess
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[0] / "qa" / "audit_download_gap.py"),
             "--days", str(days)],
            capture_output=True, text=True, timeout=600)
        for line in proc.stdout.splitlines():
            if line.startswith("① filings 테이블에 없음"):
                summary["missing_filing"] = int(line.split(":")[1].strip().split("건")[0].replace(",", ""))
            elif line.startswith("② filings 에는 있으나"):
                summary["not_downloaded"] = int(line.split(":")[1].strip().split("건")[0].replace(",", ""))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[audit] DART 대조 실패(비치명적): {type(exc).__name__}: {exc}")

    # ② 당일 다운로드분 파일 실재 확인(§5.4 최후 안전망)
    try:
        with get_session() as s:
            # ⓪-4 로 아카이브된 기업은 제외한다. 원문이 raw_report 밖으로 **의도적으로**
            # 옮겨진 것이라 '유실'이 아니다. 빼지 않으면 completed → pending 으로 되돌려
            # 원장이 영구히 어긋난다(어제 받고 오늘 폐지 확정된 기업에서 실제로 발생).
            rows = s.execute(text("""
                SELECT dt.rcept_no, dt.file_path FROM download_tasks dt
                WHERE dt.status = 'completed' AND dt.file_path IS NOT NULL
                  AND dt.completed_at >= current_date - 1
                  AND NOT EXISTS (
                      SELECT 1 FROM filings f
                      JOIN corporations c ON c.corp_code = f.corp_code
                      WHERE f.rcept_no = dt.rcept_no AND c.archive_path IS NOT NULL)
            """)).fetchall()
            gone = [r[0] for r in rows if not Path(r[1]).exists()]
            if gone:
                s.execute(text("""
                    UPDATE download_tasks SET status = 'pending'
                    WHERE rcept_no = ANY(:r)
                """), {"r": gone})
                s.commit()
                summary["vanished_files"] = len(gone)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[audit] 파일 실재 확인 실패(비치명적): {type(exc).__name__}: {exc}")

    bad = summary["missing_filing"] + summary["not_downloaded"] + summary["vanished_files"]
    msg = (f"[audit] 완전성 — 미탐지 {summary['missing_filing']} · "
           f"미다운로드 {summary['not_downloaded']} · 유실복구 {summary['vanished_files']}")
    if bad:
        logger.error(msg + "  ⚠ 수집 누락 발견!")
        try:
            from scripts.notify import notify_failure
            notify_failure("수집 완전성 경고", msg)
        except Exception:  # noqa: BLE001
            pass
    else:
        logger.success(msg)
    return summary


def _sync_delisting() -> dict:
    """⓪-3 상장폐지 판정 — 상태(DB)만 갱신한다. **원문 파일은 여기서 건드리지 않는다.**

    여기서 하는 것: delisting_status(candidate/confirmed/reinstated) + delisted_at 기록.
    파일 조치는 판정과 분리해 다음 단계(⓪-4)에서 한다 — 판정이 틀렸을 때 상태만 되돌리면
    되는 구간을 남겨두기 위해서다.

    판정에는 G0(소스 신뢰)·G1(연속 부재)·G2(교차 신호)·G3(일일 상한)·G4(알림) 가 걸려 있고,
    폐지 명부처럼 폐지일·사유가 명시된 **양성 증거**는 G1 을 건너뛴다(collector/delisting.py).

    비치명적 — 실패해도 수집은 계속한다.
    """
    try:
        from collector import krx_client as kc
        from collector.corp_collector import _get_krx_universe
        from collector.delisting import evaluate

        universe, market_status = _get_krx_universe()
        _, results = kc.fetch_all()
        listed = kc.listed_codes(list(results.values())) or set(universe or {})
        registry = kc.fetch_delisted()

        r = evaluate(listed, market_status, krx_mode=universe is not None,
                     apply=True, delisted_registry=registry)
        if r["skipped"]:
            logger.warning(f"[collect] ⓪-3 상장폐지 판정 스킵 — {r['reason']}")
            return {"delisting": "skipped"}

        c = r["counts"]
        logger.info(f"[collect] ⓪-3 상장폐지 — 후보 {c['candidate']} · 확정 {c['confirmed']} · "
                    f"복귀 {c['reinstated']} · 보류 {c['hold']}")
        return {"delisting_confirmed": c["confirmed"], "delisting_candidate": c["candidate"]}
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⓪-3 상장폐지 판정 실패(비치명적): {type(exc).__name__}: {exc}")
        return {"delisting": "error"}


def _sync_delisting_archive() -> dict:
    """⓪-4 상장폐지 확정분 원문 조치 — NAS 아카이브 이관 + SD 백업 폴더 삭제.

    사용자 결정(2026-08-01): 원래 수동이던 §6.4/§6.4b 를 데일리 자동으로 돌린다.
    · NAS: raw_report/{시장}/{기업}/ → archive/delisted/{연도}/{기업}/ **이동**(영구 보존, D1)
    · SD : 같은 폴더 **삭제** — NAS 아카이브 실물+파일 수를 대조한 뒤에만

    ★ 순서가 중요하다: 반드시 ⑥ 미러보다 **먼저** 돌아야 한다. 원문이 raw_report 밖으로
      나간 뒤에 미러가 돌아야 방금 지운 SD 폴더를 미러가 다시 채우지 않는다.

    오탐 복원: `scripts/delisting_manage.py --restore <corp_code> --apply`
      (아카이브에서 원위치 + 상태 해제. SD 는 다음 미러가 다시 채운다.)

    ★ `--standardize-only`(재개) 경로에는 **일부러 배선하지 않는다.** 재개는 이미 받아둔
      원문을 다시 파싱하는 모드라 파일을 옮기면 그 실행 자신의 입력이 사라진다.
      (파서 편입 런북의 "두 call site" 규칙에 대한 명시적 예외 — 암묵적 누락이 아니다.)

    비치명적 — 실패해도 수집은 계속한다. 상한 초과·정합 불일치는 메일로 알린다.
    """
    try:
        from collector.delisting_archive import run_daily
        r = run_daily(apply=True)
        if r["archived"] or r["backup_purged"] or r["archive_capped"]:
            logger.info(f"[collect] ⓪-4 원문 이관 — 아카이브 {r['archived']}개 · "
                        f"SD 정리 {r['backup_purged']}개({r['backup_purged_mb']:.0f}MB)"
                        f"{' · ⚠상한초과로 중단' if r['archive_capped'] else ''}")
        return r
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⓪-4 원문 이관 실패(비치명적): {type(exc).__name__}: {exc}")
        return {"delisting_archive": "error"}


def _run_mirror_and_audit(days: int) -> dict:
    """⑥ NAS→SD 덧붙이기 미러 + ⑦ 수집 완전성 감사. 둘 다 비치명적(수집을 되돌리지 않는다)."""
    out: dict = {}
    try:
        from scripts.sync_storage_mirror import check_freshness, run_mirror
        r = run_mirror()
        out["mirror"] = r.get("status")
        out["mirror_files"] = r.get("files_sent")
        check_freshness()      # `--delete` 를 뺀 대가 — 백업이 조용히 낡는 것 감시
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑥ 미러 실패(비치명적): {type(exc).__name__}: {exc}")
        out["mirror"] = "error"
    try:
        out.update(_audit_completeness(days))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑦ 완전성 감사 실패(비치명적): {type(exc).__name__}: {exc}")
    return out


def _sync_regulatory(lookback_days: int = 5) -> None:
    """시장조치(관리종목/상장폐지/매매정지 등) 감지 — 정기보고와 무관하게 매일 상시 실행.
    비치명적 실패(네트워크 등)는 본 수집을 막지 않는다. lookback_days 여유로 결측 방지."""
    try:
        from collector.dart_extra import sync_regulatory_events
        end_de = date.today().strftime("%Y%m%d")
        bgn_de = (date.today() - timedelta(days=lookback_days)).strftime("%Y%m%d")
        n = sync_regulatory_events(bgn_de, end_de)
        if n:
            logger.info(f"[collect] ⓪-1 시장조치 이벤트 신규 {n}건(관리종목/상장폐지/매매정지 등)")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⓪-1 시장조치 이벤트 동기화 실패(비치명적): {exc}")


def _sync_capital(lookback_days: int = 5) -> None:
    """B2 — 자본이벤트(증자/감자/CB·BW·EB/자기주식) 감지. 정기보고와 무관하게 매일 상시.
    비치명적 실패(네트워크 등)는 본 수집을 막지 않는다."""
    try:
        from collector.db import get_session
        from collector.dart_capital import (capital_sync_start, last_capital_fetch_date,
                                            sync_capital_events)
        today = date.today()
        with get_session() as s:
            last = last_capital_fetch_date(s)
        # R337: resume from the last successful store so a stopped daily job leaves no gap
        bgn_de = capital_sync_start(today, last, lookback_days).strftime("%Y%m%d")
        end_de = today.strftime("%Y%m%d")
        n = sync_capital_events(bgn_de, end_de)
        if n:
            logger.info(f"[collect] ⓪-2 자본이벤트 신규 {n}건(증자/감자/CB·BW·EB/자기주식)")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⓪-2 자본이벤트 동기화 실패(비치명적): {exc}")


def _sync_cf_da(corps: list[str]) -> None:
    """④-2 비용성격 주석 확장항목 복원 — 신규 표준화 기업의 '비용의 성격별 분류' 주석에서
    note.employee_benefits/note.raw_materials_used(EXTENDED_CATALOG 등재)를 뽑아
    extended_facts_v3 에 적재한다. 비치명(수집 계속).

    ★2026-09-01(fact_v2 GC 트랙, `docs/plans/factv2_sync_scripts_migration_design_2026-09-01.md`
    §2 Track 2, 사용자 결정) — `collector/cf_da_sync.py`(CF 본문/주석에서 D&A 복원 →
    fact_v2 upsert) 호출을 여기서 제거했다. 실측 결과 그 fact_v2 쓰기는 2026-09-01
    std_financials_v2 DROP 이후 이미 아무도 읽지 않는 죽은 경로였다(유일 소비자
    `fin2/standardize/build.py::standardize_corp()`가 RuntimeError 가드, v3 쪽
    D&A(`fin2/layer3/note_da.py`)는 fact_v2 를 안 읽고 note_lines 만 읽음) — 지금
    끄는 것은 사용자에게 새로 손실을 주는 게 아니라 죽은 야간 작업을 멈추는 것이다.
    파일 자체(`collector/cf_da_sync.py`)는 보존(재검토 시 참고용).

    ★2026-08-30(valuation_daily_blockers_da_netdebt_design_2026-08-30.md §5 순서1) — std_v2
    재전파 호출은 sync 함수에서 제거됐다(std_v2 소비자 없음)."""
    if not corps:
        return
    try:
        from collector.expense_nature_sync import sync_expense_nature
        res2 = sync_expense_nature(corps=corps, year_min=2024)
        if res2["corps"]:
            logger.info(f"[collect] ④-2 비용성격 주석 확장항목 복원 — 기업 {res2['corps']} · "
                        f"note fact {res2['facts']:,}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-2 비용성격 주석 확장항목 복원 실패(비치명적): {exc}")


def _sync_layer2_lines(corps: list[str]) -> None:
    """④-3 계층2 증분 적재 — 신규 보고서를 **본문(report_lines) + 주석(note_lines)** 으로 전사.

    이게 없으면 백필을 끝내도 신규 공시분이 영영 적재되지 않는다(주석 2026-07-28 배선,
    **본문 2026-07-31 배선** — 그전까지 본문은 배치 전용이라 데일리 경로에 없었다).
    계층3 이 두 테이블을 다 읽으므로 데일리로 따라가야 한다.
    비치명(수집 계속). 벌크 백필과 달리 인덱스는 그대로 두고 증분 INSERT 만 한다.

    ★이 함수는 **두 call site** 에서 불린다(메인 ④-3 · `--standardize-only` 재개) —
      `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①. 하나만 배선하면
      재개 경로에서 조용히 빠진다."""
    if not corps:
        return
    try:
        from collector.note_lines_sync import sync_layer2_lines
        res = sync_layer2_lines(corps=corps)
        if res["filings"]:
            logger.info(f"[collect] ④-3 계층2 전사 — 기업 {res['corps']} · "
                        f"보고서 {res['filings']:,} · 주석 {res['rows']:,}행 · "
                        f"본문 {res['body_rows']:,}행 (실패 {res['errors']})")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-3 계층2 전사 실패(비치명적): {exc}")


def _sync_attached_notes(corps: list[str]) -> None:
    """④-3b 첨부 감사·검토보고서의 주석 (R435, docs/plans/attached_report_notes_2026-12-19.md).

    본문이 "주석은 첨부된 감사·검토보고서 참조"라고만 쓴 필링(판정 `fin2/extract/attached_note_ref.py`)에서, 본문에 그 기준의
    주석 행이 없으면 첨부의 주석을 받아(`<rcept>.att<N>.xml`) `note_lines.source_doc=N` 으로 적재한다. ④-3(`_sync_layer2_lines`)
    **직후** · ④-6(std_v3 재빌드) **직전** — 본문 주석 행이 있어야 기준별 필요 여부를 알고, 첨부 행이 계층3 에 반영돼야 한다.
    최근 45일 필링만(늦게 올라오는 첨부는 14일 재시도). 비치명(수집 계속). PRIMARY 저장소가 아니면 쓰지 않고 건너뛴다.

    ★이 함수는 `_run_standardize_batches` 안에서 불리며, 그 함수를 메인 ④ 와 `--standardize-only` 재개가 **둘 다** 부르므로
      두 call site(런북 A3)가 한 곳으로 충족된다."""
    if not corps:
        return
    try:
        from datetime import date, timedelta
        from collector.attached_report import sync_attached_notes
        res = sync_attached_notes(corps, since=(date.today() - timedelta(days=45)).strftime("%Y%m%d"))
        if res["blocked"]:
            logger.warning(f"[collect] ④-3b 첨부 주석 건너뜀(쓰기 차단): {res['blocked']}")
        elif res["triggered"] or res["errors"]:
            logger.info(f"[collect] ④-3b 첨부 주석 — 후보 {res['candidates']:,} · 대상 {res['triggered']} · "
                        f"수집 {res['fetched']} · 적재 {res['loaded_filings']}필링 {res['rows']:,}행 (실패 {res['errors']})")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-3b 첨부 주석 실패(비치명적): {exc}")


_UNIT_SELF_CONTRADICTION_LOG = (Path(__file__).resolve().parents[1] / "logs"
                                / "unit_self_contradiction_pending.jsonl")


def _report_unit_self_contradiction(corps: list[str]) -> None:
    """④-3b R169 — report (never fix) newly loaded filings whose declared unit is proven
    wrong. The fix is a tracked data file (`fin2/extract/data/unit_self_contradiction_
    overrides.json`) that only `scripts/unit_self_contradiction_scan.py --apply` in the fix
    worktree writes; the daily job must not dirty it. Findings are appended to
    `logs/unit_self_contradiction_pending.jsonl` for the next fix batch.

    Called from `_run_standardize_batches`, which both call sites (main ④ and
    `--standardize-only`) go through — runbook A3 is satisfied by that single place."""
    if not corps:
        return
    try:
        import json

        from collector.db import get_session
        from fin2.audit.unit_self_contradiction import scan_rcept, suspect_rcepts
        from fin2.extract.report_lines import _PROVED_UNIT_OVERRIDES
        with get_session() as s:
            suspects = [r for r in suspect_rcepts(s, 2015, corps, include_undeclared=True,
                                                  parsed_since=date.today() - timedelta(days=3))
                        if r not in _PROVED_UNIT_OVERRIDES]
            found = [row for rc in suspects for row in scan_rcept(s, rc, set(suspects))]
        # Genuinely huge 백만원 sections (e.g. securities gross trading flows) match other
        # filings only at x10^6 — not a defect, and they would be re-reported every day.
        found = [r for r in found if r.get("decision", "").startswith("confirmed:")
                 or not r.get("hits", {}).get("1000000")]
        if not found:
            return
        _UNIT_SELF_CONTRADICTION_LOG.parent.mkdir(parents=True, exist_ok=True)
        with _UNIT_SELF_CONTRADICTION_LOG.open("a", encoding="utf-8") as f:
            for row in found:
                f.write(json.dumps({**row, "seen_at": date.today().isoformat()},
                                   ensure_ascii=False) + "\n")
        n_conf = sum(1 for r in found if r.get("decision", "").startswith("confirmed:"))
        logger.warning(f"[collect] ④-3b R169 단위 자기모순 의심 — 필링 {len(suspects)} · "
                       f"섹션 {len(found)}(확정 {n_conf}) → {_UNIT_SELF_CONTRADICTION_LOG}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-3b R169 단위 자기모순 탐지 실패(비치명적): {exc}")


def _sync_xbrl_instance_lines(corps: list[str]) -> None:
    """④-4 계층2 증분 적재 — DART 표준 XBRL instance zip(`file_type='xbrl_zip'`) 경로.

    `_sync_layer2_lines`(④-3, `file_type='xml'`)와 대상이 다른 별도 파이프라인이다 —
    `document.xml`(014, "파일없음")로 XML 본문을 못 받은 필링을 다운로더가 XBRL instance
    zip 으로 폴백 수집했을 때만 대상이 생긴다(`collector/downloader.py::
    _try_xbrl_instance_fallback`, Phase 2). 본문(BS/IS/CF/SCE)만 만든다 — 주석 없음
    (`fin2/extract/report_lines_xbrl.py` 모듈 docstring).

    ★이 함수도 **두 call site** 에서 불려야 한다(메인 ④-4 · `--standardize-only` 재개) —
      `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①, `_sync_layer2_lines`
      와 동일 원칙. 비치명(수집 계속)."""
    if not corps:
        return
    try:
        from collector.xbrl_instance_lines_sync import sync_xbrl_instance_lines
        res = sync_xbrl_instance_lines(corps=corps)
        if res["filings"]:
            logger.info(f"[collect] ④-4 XBRL 원문 계층2 전사 — 기업 {res['corps']} · "
                        f"보고서 {res['filings']:,} · 본문 {res['rows']:,}행 · "
                        f"표 {res['table_rows']:,} (실패 {res['errors']})")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-4 XBRL 원문 계층2 전사 실패(비치명적): {exc}")


def _sync_missing_industry() -> None:
    """Industry code (KSIC) of newly listed corps, before layer 3 (R450). Called inside `_sync_std_v3`, which both call
    sites (main, `--standardize-only`) go through. Non-fatal."""
    try:
        from scripts.collect_industry import sync_missing
        res = sync_missing()
        if any(res.values()):
            logger.info(f"[collect] 업종 코드 — 채움 {res['filled']} · 없음 {res['empty']} · 오류 {res['err']}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] 업종 코드 수집 실패(비치명적): {exc}")


def _sync_std_v3(corps: list[str]) -> dict:
    """④-6 계층3 std_v3 신규 배선 — `report_lines`(+`note_lines`)로부터 `std_financials_v3`
    를 corp 단위로 재빌드한다(`fin2.layer3.build.build_corp`, 기간·basis 단위
    delete-then-insert, 멱등 — 재실행해도 무손상, std_v3_daily_wiring_plan_2026-08-30.md §1-2).

    ★ 반드시 `_sync_xbrl_instance_lines`(④-4) **직후** · `_verify_and_log`(⑤) **직전**에서만
    호출한다. `build_corp`가 `report_lines`를 읽으므로 계층2의 xml 경로(④-3)와 xbrl_zip
    경로(④-4)가 둘 다 끝난 뒤여야 한다 — ④-4보다 먼저 돌면 xbrl_zip-only 기업이 누락된다
    (같은 문서 §1-4/§1-5).

    ★이 함수는 **두 call site**에서 불려야 한다(메인 ④-6 · `--standardize-only` 재개) —
    `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①.

    corp 단위 try/except로 격리(하나 실패해도 나머지 corp은 계속) + 함수 전체를 다시
    비치명적으로 감쌈(런북 A2). 실패 corp은 "failed"에 담아 반환한다 — `_verify_and_log`가
    이 목록을 명시적 실패로 승격시켜, std_v3 빌드가 실패한 corp이 "감사 대상 0건"으로
    조용히 통과하는 false-green을 막는다(D1).
    """
    out = {"corps": 0, "rows": 0, "failed": []}
    if not corps:
        return out
    try:
        from collector.db import get_session
        from fin2.layer3.build import build_corp

        _sync_missing_industry()
        for corp in corps:
            try:
                with get_session() as session:
                    out["rows"] += build_corp(session, corp)  # from DEFAULT_YEAR_MIN (2014+)
                out["corps"] += 1
            except Exception as exc:  # noqa: BLE001
                out["failed"].append(corp)
                logger.warning(f"[collect]   ④-6 std_v3 {corp} 실패: {type(exc).__name__}: {exc}")
        if out["corps"] or out["failed"]:
            fail_note = f" (실패 {len(out['failed'])})" if out["failed"] else ""
            logger.info(f"[collect] ④-6 계층3 std_v3 — 기업 {out['corps']} · 행 {out['rows']:,}{fail_note}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-6 계층3 std_v3 전체 실패(비치명적): {type(exc).__name__}: {exc}")
    return out


def _sync_calendar_v3(corps: list[str]) -> dict:
    """④-7 Layer 2 달력정규화(calendarize) v3 신규 배선 — `std_financials_v3`(그날 ④-6이
    갱신한 corp)로부터 이산분기(메모리)→달력분기/연도를 재계산해 `std_financials_calendar`
    를 채운다(`fin2.standardize.calendar_v3.calendarize_corp_v3`, corp+basis 단위
    delete-then-insert — 멱등, 재실행해도 무손상).

    docs/plans/calendar_v3_migration_scoping_2026-09-02.md §2/§4-3 — `_sync_std_v3`(④-6)
    직후에서만 호출한다(달력화는 std_v3 as-filed 행을 소스로 하므로 그게 그날치로 갱신된
    뒤여야 함). **Gate B 비대상**(calendar.py 모듈독스트링 — "어느 단일 보고서에도 없는
    계산값", 파생 플래그) — `_verify_and_log`의 Gate B 승격 대상 아님, ④-6과 달리
    `agg["std_v3_failed"]`에 합류시키지 않고 자체 로그로만 남긴다.

    ★이 함수는 **두 call site**에서 불려야 한다(메인 ④-7 · `--standardize-only` 재개) —
    `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①.

    corp 단위 try/except로 격리(하나 실패해도 나머지 corp은 계속) + 함수 전체를 다시
    비치명적으로 감쌈(런북 A2).
    """
    out = {"corps": 0, "rows": 0, "failed": []}
    if not corps:
        return out
    try:
        from collector.db import get_session
        from fin2.standardize.calendar_v3 import calendarize_corp_v3

        for corp in corps:
            try:
                with get_session() as session:
                    out["rows"] += calendarize_corp_v3(session, corp)
                out["corps"] += 1
            except Exception as exc:  # noqa: BLE001
                out["failed"].append(corp)
                logger.warning(f"[collect]   ④-7 calendar_v3 {corp} 실패: {type(exc).__name__}: {exc}")
        if out["corps"] or out["failed"]:
            fail_note = f" (실패 {len(out['failed'])})" if out["failed"] else ""
            logger.info(f"[collect] ④-7 달력정규화 calendar_v3 — 기업 {out['corps']} · "
                        f"행 {out['rows']:,}{fail_note}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-7 달력정규화 calendar_v3 전체 실패(비치명적): {type(exc).__name__}: {exc}")
    return out


def _sync_shares_transcribe(corps: list[str]) -> None:
    """④-5 계층2 cross-cutting 전사 — 신규 정기보고서 '주식의 총수 등' 절 →
    `report_shares_outstanding`(std_v3_dq_shares_period_backfill_plan_2026-08-09.md §3.3, Phase 2).

    이게 없으면 소급 백필을 끝내도 신규 공시분의 발행주식수가 영영 적재되지 않는다 —
    `_sync_layer2_lines`(④-3)와 동일한 이유. 계층3(`build_corp`)가 이 테이블을 조인해
    std_v3.shares_out 을 채운다(원문 직접 read 없음).

    ★이 함수는 **두 call site** 에서 불린다(메인 ④-5 · `--standardize-only` 재개) —
      `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①. 하나만 배선하면
      재개 경로에서 조용히 빠진다. 비치명(수집 계속)."""
    if not corps:
        return
    try:
        from fin2.extract.shares_transcribe import sync_shares_transcribe
        res = sync_shares_transcribe(corps=corps)
        if res["filings"]:
            logger.info(f"[collect] ④-5 발행주식수 전사 — 기업 {res['corps']} · "
                        f"보고서 {res['filings']:,} · 적재 {res['rows']:,} (실패 {res['errors']})")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④-5 발행주식수 전사 실패(비치명적): {exc}")


def _sync_biz_metrics(corps: list[str], pending: dict | None = None) -> None:
    """B4+Phase3+B5 — 새로 수집된 기업의 사업보고서 '사업의 내용' 본문표 → biz_metrics.

    한 진입점(`parse_biz_metrics`)이 세 파서를 모두 방출한다:
      · B4  생산능력/생산실적/가동률            (biz_section)
      · P3  부문·수출/내수 매출실적(metric='sales', channel)  (sales_section)
      · B5  캡션 카탈로그 — 제품/원재료 현황·가격변동추이·생산설비·부문별 재무·점유율·
            매출처·투자계획·지식재산권 + 업종특수(보험/증권/건설/제약)  (biz_catalog)
    따라서 파서를 늘려도 이 배선은 바뀌지 않는다. 여기서는 이번에 표준화된 기업의 최신 사업보고서만
    대상이고, 분기·반기 부문별 실적은 아래 별도 블록(biz_metrics_periodic, R289)이 맡는다. 비치명적 실패는 본 수집을 막지 않는다(rcept 단위 멱등)."""
    if not corps:
        return
    try:
        from collector.biz_metrics import sync_biz_metrics
        agg = sync_biz_metrics(corps, latest_only=True)
        if agg.get("metric_rows"):
            logger.info(f"[collect] ⑤-1 사업지표(생산·가동률+부문/수출입 매출) 기업 {agg['corps']} · "
                        f"표 {agg['tables']} · 지표행 {agg['metric_rows']:,}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤-1 사업지표 수집 실패(비치명적): {exc}")
    # R288/R289 (2026-10-28): 분기·반기보고서의 부문별 사업 실적 → biz_metrics_periodic.
    # 이 헬퍼가 두 call site(메인 · --standardize-only 재개) 양쪽에서 불리므로 여기 한 곳이면 된다.
    try:
        from collector.biz_metrics_periodic import sync_biz_periodic
        agg = sync_biz_periodic(corps, latest_only=True)
        if agg.get("metric_rows") or agg.get("order_rows"):
            logger.info(f"[collect] ⑤-1b 분기·반기 사업실적 기업 {agg['corps']} · "
                        f"지표행 {agg['metric_rows']:,} · 수주행 {agg['order_rows']:,}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤-1b 분기·반기 사업실적 수집 실패(비치명적): {exc}")
    # R355: the two calls above only see each corp's latest fiscal year. A pending filing of an
    # older year (late download, re-download of a past period) gets its own year-scoped sync.
    if pending:
        _sync_biz_pending_years(pending)


def _sync_biz_pending_years(pending: dict) -> None:
    from collector.biz_metrics import sync_biz_metrics_corp
    from collector.biz_metrics_periodic import sync_biz_periodic
    from collector.db import get_session
    done = {"annual": 0, "periodic": 0, "err": 0}
    for corp, keys in sorted(pending.items()):
        years = {y for y, t in keys if t == "annual"}
        pyears = {y for y, t in keys if t in ("half", "quarter")}
        for y in sorted(years):
            try:
                with get_session() as s:
                    sync_biz_metrics_corp(s, corp, y)
                    s.commit()
                done["annual"] += 1
            except Exception as exc:  # noqa: BLE001
                done["err"] += 1
                logger.warning(f"[collect] ⑤-1c {corp} {y} annual 실패(비치명적): {exc}")
        for y in sorted(pyears):
            agg = sync_biz_periodic([corp], year=y)
            done["periodic"] += 1
            done["err"] += agg.get("err", 0)
    logger.info(f"[collect] ⑤-1c 미처리 필링 연도별 사업지표 — annual {done['annual']} · "
                f"periodic {done['periodic']} · 오류 {done['err']}")


def _sync_order_backlog(corps: list[str]) -> None:
    """B1(→B4) — 새로 수집된 기업의 사업보고서 본문 수주상황 → order_backlog.
    사업의 내용 절은 annual 에만 있어 이번에 표준화된 기업의 최신 사업보고서만 대상.
    비치명적 실패는 본 수집을 막지 않는다(rcept 단위 멱등). v1 은 계약잔액/수주잔고
    컬럼이 명시된 표만 채택 — 진행률%만 있는 표는 낮은신뢰도라 자연 스킵."""
    if not corps:
        return
    try:
        from collector.order_backlog import sync_order_backlog
        agg = sync_order_backlog(corps, latest_only=True)
        if agg.get("rows"):
            logger.info(f"[collect] ⑤-2 수주상황 기업 {agg['corps']} · 행 {agg['rows']:,}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤-2 수주상황 수집 실패(비치명적): {exc}")


def _sync_doc_sections(corps: list[str]) -> None:
    """⑤-3 — 신규 표준화 기업의 배당·주주·임원·직원·임원보수·타법인출자·자기주식 10개 테이블을
    **원문** 비재무 섹션 표(계층2 doc_section_tables)에서 다시 만든다(API→문서 전환,
    docs/plans/api_to_document_migration_plan_2026-10-05.md, 2026-10-05 컷오버로 DART API 6종
    `_sync_periodic_apis` 를 대체). 계층2 적재는 ④ 의 note_lines_sync 가 같은 필링에서 이미 했다.
    ★두 call site(메인 · `--standardize-only` 재개) 모두 배선. 비치명적."""
    if not corps:
        return
    try:
        from collector.doc_sections_sync import sync_doc_sections
        agg = sync_doc_sections(corps)
        logger.info(f"[collect] ⑤-3 원문 비재무 섹션 10테이블 기업 {len(corps)} · "
                    + " · ".join(f"{t} {n:,}" for t, n in agg.items() if n))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤-3 원문 비재무 섹션 동기화 실패(비치명적): {exc}")


def _run_curated_key_scan() -> None:
    """④ 후속 — Gate B curated 키 재생성기(§5-B, 2026-08-19 확정 범위 1차 구현,
    docs/plans/gateb_curated_key_regenerator_design_2026-08-18.md) 전수 패턴 스캔.

    R15~R33 다수가 (corp,fy,period[,basis]) 리터럴 override 로 구현돼 있어, 새 필링이
    같은 부류로 들어와도 자동으로 안 잡힌다(stale). 여기서 **corp 무관 전수** 재스캔해
    신규/재발 후보를 `curated_key_candidates` 에 적재하고(자동 코드 반영 없음, §5-A),
    1건 이상이면 macOS 알림(§6 결정사항 1).

    ★이 함수는 **두 call site** 에서 불려야 한다(메인 · `--standardize-only` 재개) —
      `docs/runbook_new_parser_pipeline_integration.md` 체크리스트 ①과 동일 원칙.
      `corps` 인자를 받지 않는다 — 스캔 모집단이 이번에 처리된 기업이 아니라 전체
      report_lines/face_audit 패턴이라(§5-A, 신규 corp 축까지 잡아야 lateral 후보를
      놓치지 않음), 매 호출 corp 무관하게 항상 전수로 돈다. 비치명(수집 계속)."""
    try:
        from fin2.audit.curated_key_scan import run_all_scans
        res = run_all_scans(notify=True)
        logger.info(f"[collect] ④+ curated 키 재생성기 — 신규후보 {res['total_new']}건 · "
                    f"소멸후보 {res['total_vanished']}건")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ④+ curated 키 재생성기 실패(비치명적): {exc}")


def _refresh_valuation_daily() -> None:
    """A4a — 수집 후 valuation_daily matview 갱신(CONCURRENTLY, 읽기 비차단). 비치명적 실패."""
    try:
        from scripts.refresh_valuation_daily import refresh
        refresh(concurrent=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] valuation_daily 갱신 실패(비치명적): {exc}")


# R355: corps the post stages (⑤) pick up besides today's ④ corps, per run. Bounded so a large
# backlog spreads over several nights instead of stretching one daily.
POST_STAGE_CATCHUP_MAX = 300


def _run_post_stages(agg: dict, args, affected: list[str]) -> None:
    """R355 — ⑤ Gate B + biz + order backlog + doc sections for today's ④ corps AND every corp
    with a downloaded filing that never went through ⑤ (pipeline_post_stage_done), then mark
    those filings done. Before R355 the post stages only saw today's ④ corps, and ④ selects by
    "std_v3 lacks the period" — run 60 (2026-11-16) died after ④ batch 20/34, an out-of-band
    std rebuild then filled std_v3, and 529 corps never got ⑤. Both call sites use this."""
    from app.data import collect
    t0 = collect.db_now_utc()
    try:
        pending = collect.post_stage_pending(limit_corps=POST_STAGE_CATCHUP_MAX)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤ 미처리 필링 조회 실패(비치명적, 오늘 ④ 기업만): {exc}")
        pending = {}
    extra = sorted(set(pending) - set(affected))
    if extra:
        logger.info(f"[collect] ⑤ 미처리 필링 기업 {len(extra)}개 추가(오늘 ④ 밖, R355)")
    post = sorted(set(affected) | set(pending))
    agg["ok_corps"] = sorted(set(agg.get("ok_corps") or []) | set(extra))
    _verify_and_log(agg, args)
    _sync_biz_metrics(post, pending)
    _sync_order_backlog(post)
    _sync_doc_sections(post)
    try:
        n = collect.mark_post_stage_done(post, t0)
        logger.info(f"[collect] ⑤ 완료 표시 — 기업 {len(post)} · 필링 {n:,}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[collect] ⑤ 완료 표시 실패(비치명적, 다음 실행이 다시 집음): {exc}")


def _verify_and_log(agg: dict, args) -> None:
    """수집 후 DQ 게이트 실행·로깅. **오늘 신규** fail_a/value_diff(확정 불일치) 발견 시 loud error.

    ★2026-08-30(D1, std_v3_daily_wiring_plan_2026-08-30.md) — `agg["std_v3_failed"]`
    (④-6 `_sync_std_v3`가 반환한 실패 corp 목록)을 감사 결과와 무관하게 명시적 실패로
    승격한다. ④-6이 런북 A2에 따라 비치명적으로 감싸여 있어, 실패해도 파이프라인은 계속
    가지만 그 corp은 std_v3에 새 행이 없다 — 그대로 두면 source="v3" 감사가 "대상 0건"
    으로 조용히 "이상없음"을 반환하는 false-green이 재발한다(위 gb_args 주석의 경고).

    ★2026-09-01(Phase B 4-6, gateb_phaseb_line_audit_v3_migration_design_2026-09-01.md
    §Phase4-6) — 알림 판단 기준을 절대치(`gb_fail_a`/`line_value_diff` > 0)에서
    **어제 대비 신규 증가분**(`new_gb_fail_a`/`new_line_value_diff`, `run_dq_gate()` 산출)
    으로 바꿨다. 절대치는 계속 집계해 메시지에 표시하지만(가시성 유지), loud error 발화는
    신규분에만 건다 — Phase 4 전수재감사로 확정된 잔존 배경잡음(fail_a 209건, 원인 R-트랙
    후보로 등재·§7)이 관련 corp이 신규 공시를 낼 때마다 매번 재발화하던 문제를 없앤다.
    """
    ok = agg.get("ok_corps") or []
    std_v3_failed = agg.get("std_v3_failed") or []
    if getattr(args, "no_verify", False) or not (ok or std_v3_failed):
        return
    # R346-b: incremental by fingerprint every day; a full re-audit only on request.
    full = bool(getattr(args, "verify_full", False))
    mode = "전체 재감사" if full else "증분 재감사(입력 지문이 바뀐 것만)"
    logger.info(f"[verify] DQ 게이트 — {len(ok)}개 기업 Gate B(보고서==DB)+항등식 {mode}(fy≥{args.verify_fy_min})")
    summ = run_dq_gate(ok, args.verify_fy_min, full=full) if ok else {
        "corps": 0, "gb_fail_a": 0, "line_value_diff": 0, "dq3": 0,
        "new_gb_fail_a": 0, "new_line_value_diff": 0, "fail_corps": []}
    msg = (f"[verify] 완료 — 검사 {summ['corps']} · "
           f"fail_a {summ['gb_fail_a']}(신규 {summ['new_gb_fail_a']}) · "
           f"line_value_diff {summ['line_value_diff']}(신규 {summ['new_line_value_diff']}) · "
           f"DQ3(항등식위반) {summ['dq3']}"
           + (f" · std_v3 빌드실패 {len(std_v3_failed)}" if std_v3_failed else ""))
    if summ["new_gb_fail_a"] or summ["new_line_value_diff"] or std_v3_failed:
        logger.error(msg + "  ⚠ 오늘 신규 보고서≠DB 확정 불일치 또는 std_v3 빌드 실패 발견!")
        for corp, fa, vd, dq, new_fa, new_vd in summ["fail_corps"]:
            logger.error(f"[verify]   {corp}: fail_a={fa}(신규{new_fa}) "
                         f"value_diff={vd}(신규{new_vd}) dq3={dq}")
        for corp in std_v3_failed:
            logger.error(f"[verify]   {corp}: std_v3 빌드 실패(false-green 방지 위해 명시 승격)")
    elif summ["dq3"]:
        logger.warning(msg + "  (DQ3=항등식 경고, 비차단 — corp_verify_status 기록됨)")
    elif summ["gb_fail_a"] or summ["line_value_diff"]:
        logger.warning(msg + "  (기존 잔존 불일치 — 오늘 신규 아님, R-트랙 후보로 별도 추적 중)")
    else:
        logger.success(msg)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=str, default="7",
                    help="최근 N일 정기공시 확인. 'auto' = 마지막 성공 실행 이후를 자동 회수"
                         "(3일 겹침·90일 상한). 고정값은 장애 시 그 기간을 영구 누락시킨다")
    ap.add_argument("--download-only", action="store_true",
                    help="⓪~③+미러+감사만 — 파싱·표준화·계층2/3 적재는 전부 생략. "
                         "계층3 재설계 중 데일리 운영용(계획 §5.1)")
    ap.add_argument("--timeout", type=int, default=300, help="기업당 파싱·표준화 타임아웃(초)")
    ap.add_argument("--standardize-only", action="store_true",
                    help="①②③ 건너뛰고 ④(파싱·표준화)만 — 다운로드는 됐는데 표준화 남은 전체 기업 대상. 중단 후 재개용")
    # ⓪ 유니버스 갱신 + 상장폐지 판정은 **기본 ON**.
    #   예전엔 opt-in 이라 플래그를 안 주면 신규 상장이 영원히 안 들어오고 상장폐지 판정도
    #   통째로 건너뛰었다. 데일리에서 이건 옵션이 아니라 필수 단계다.
    #   `--refresh-universe` 는 기존 호출부(plist·스크립트) 호환을 위해 받기만 하고 무시한다.
    ap.add_argument("--refresh-universe", action="store_true",
                    help="(기본 동작 — 하위호환용으로 남겨둔 무시되는 플래그)")
    ap.add_argument("--no-refresh-universe", dest="refresh_universe_off",
                    action="store_true",
                    help="⓪ 유니버스 갱신·상장폐지 판정 생략(네트워크 차단 환경 등 예외용)")
    ap.add_argument("--corps", type=str, default=None,
                    help="쉼표구분 corp_code — 이 기업들만 ④ 처리(--standardize-only 와 함께). "
                         "예: 타임아웃 스킵분 재시도")
    ap.add_argument("--no-verify", action="store_true",
                    help="⑤ 수집 후 DQ 게이트(Gate B 재감사+항등식) 생략")
    ap.add_argument("--verify-fy-min", type=int, default=2015,
                    help="DQ 게이트 Gate B 재감사 최소 회계연도(기본 2015)")
    ap.add_argument("--verify-full", action="store_true",
                    help="DQ 게이트 Gate B 를 증분이 아니라 전체 이력 재감사로")
    ap.add_argument("--skip-holidays", action="store_true",
                    help="KRX 휴장일(주말·공휴일)이면 아무것도 하지 않고 종료. 스케줄 실행(plist)용 — "
                         "손으로 돌릴 때는 주지 않으므로 휴일에도 그대로 작업할 수 있다")
    args = ap.parse_args()

    # ⓪-0 휴장일 스킵 — **저장소 계약보다 먼저**. 안 돌 날이면 볼륨조차 건드리지 않는다.
    #     정기보고서 접수·시세·상장폐지는 전부 영업일에만 생긴다.
    #     여기서 종료해도 누락은 없다: pipeline_runs 에 기록을 남기지 않으므로 워터마크가
    #     그대로 유지되고, 다음 영업일 `--days auto` 가 건너뛴 구간까지 함께 회수한다.
    if args.skip_holidays:
        from collector.market_calendar import skip_reason
        reason = skip_reason()
        if reason:
            logger.info(f"[collect] ⓪-0 {reason} — 실행 스킵(다음 영업일에 --days auto 가 회수)")
            return

    # ⓪ 저장소 계약 — 최우선. 실패면 아무것도 하지 않는다.
    #    2026-07-17 실행은 이 검사가 없어 다운로드 13/13 이 EPERM 으로 실패하는데도
    #    "비치명적"으로 넘기고 성공 로그를 남겼다.
    if not args.standardize_only:
        from collector.storage_guard import StorageContractError, assert_storage
        try:
            assert_storage(require_backup=False)
        except StorageContractError as exc:
            logger.error(f"[collect] ⓪ 저장소 계약 위반 — 수집 중단\n{exc}")
            try:
                from scripts.notify import notify_failure
                notify_failure("수집 중단 — 저장소 계약 위반", str(exc))
            except Exception:  # noqa: BLE001
                pass
            sys.exit(1)

    # ⓪-1 시장조치 감지 — 모드와 무관하게 매일 상시(정기보고 유무와 독립적인 이벤트).
    _sync_regulatory()
    # ⓪-2 자본이벤트 감지 — 마찬가지로 매일 상시.
    _sync_capital()

    from app.data import collect

    # ── 재개 모드: ④만 (이미 다운로드된 표준화 미완 전 기업, 또는 --corps 지정분) ──
    if args.standardize_only:
        if args.corps:
            affected = [c.strip() for c in args.corps.split(",") if c.strip()]
            logger.info(f"[collect] (재개) ④ 파싱·표준화 — 지정 {len(affected)}개 기업 "
                        f"(타임아웃 {args.timeout}초/기업)")
        else:
            affected = collect.needs_standardize_corps()
            logger.info(f"[collect] (재개) ④ 파싱·표준화 대상 {len(affected)}개 기업 "
                        f"(타임아웃 {args.timeout}초/기업)")
        agg = _run_standardize_batches(affected, args.timeout)
        logger.success(f"[collect] 재개 완료 — fact {agg.get('e_facts', 0):,} · "
                       f"타임아웃스킵 {agg.get('timeout', 0)} · 오류 {agg.get('errors', 0)}")
        # ④-4 XBRL instance zip 경로 — own selector (P1-1), independent of the xml-only
        # `affected` list above since xbrl_zip-only corps never appear in it. Honor an
        # explicit --corps scope (targeted retry) the same way `affected` above does;
        # otherwise scan the full pending population.
        xbrl_affected = collect.needs_xbrl_instance_corps(only=affected if args.corps else None)
        _sync_xbrl_instance_lines(xbrl_affected)

        # ④-6 계층3 std_v3 — 메인 경로와 동일 원칙(아래 `_sync_std_v3` docstring 참고).
        # 재개 경로도 두 call site 규칙(런북 A3)에 따라 반드시 여기 배선한다.
        v3_corps = sorted(set(agg.get("ok_corps") or []) | set(xbrl_affected))
        v3_agg = _sync_std_v3(v3_corps)
        agg["std_v3_failed"] = v3_agg["failed"]

        # ④-7 달력정규화 calendar_v3 — 재개 경로도 두 call site 규칙(런북 A3)에 따라
        # 반드시 여기 배선한다. ④-6이 그날 재빌드한 v3_corps 그대로 재사용.
        _sync_calendar_v3(v3_corps)

        _run_post_stages(agg, args, affected)
        _refresh_valuation_daily()
        _run_curated_key_scan()
        return

    from collector.downloader import run_downloads
    from collector.filing_collector import sync_filings

    # ⓪ 상장 유니버스 갱신 — 신규 상장 반영 + 상장폐지·제외 비활성화.
    #    네트워크(KRX/DART) 조회라 실패해도 수집은 계속(비치명적).
    if not args.refresh_universe_off:
        try:
            u = collect.refresh_universe()
            new_names = ", ".join(c.get("corp_name", "") for c in (u.get("new_corps") or [])[:20])
            deact_names = ", ".join(c.get("corp_name", "") for c in (u.get("deactivated_corps") or [])[:20])
            logger.info(f"[collect] ⓪ 유니버스 갱신 — 대상 {u.get('final_count', 0):,}개 · "
                        f"신규 {u.get('new_count', 0)} · 제외 {u.get('deactivated', 0)}")
            if new_names:
                logger.info(f"[collect]    신규: {new_names}")
            if deact_names:
                logger.info(f"[collect]    제외: {deact_names}")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[collect] ⓪ 유니버스 갱신 실패(수집은 계속): {exc}")

        # ⓪-3 상장폐지 판정 — 유니버스 갱신 직후(같은 소스를 봐야 판단이 일관된다).
        _sync_delisting()

    # ⓪-4 확정분 원문 조치(NAS 아카이브 이관 + SD 폴더 삭제).
    #     유니버스 갱신 여부와 무관하게 돌린다 — 대상은 DB 에 이미 기록된 확정분이고,
    #     ⑥ 미러보다 먼저 끝나야 지운 SD 폴더가 되살아나지 않는다.
    archive_stats = _sync_delisting_archive()

    # ① 탐지 — DART 쿼터초과([020]) 등 API 실패 시 하드 크래시 대신 정상 종료(비치명).
    #    밸류에이션 refresh 는 별도 잡(nightly_valuation_refresh)이 담당하므로 여기서 죽어도 무방.
    mode = "download_only" if args.download_only else "full"
    days, window_desc = _resolve_window(args.days, mode)
    logger.info(f"[collect] 조회 창: {window_desc}")
    run_id = _start_run(mode, days)

    try:
        disc = collect.discover_recent_corps(days)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[collect] ① 탐지 실패(수집 중단): {type(exc).__name__}: {exc}")
        _finish_run(run_id, "failed", {"stage": "discover", "error": str(exc)})
        return
    corps = disc["corps"]
    logger.info(f"[collect] ① 최근 {days}일({disc['window']}) 정기공시 "
                f"{disc['total_filings']}건 → 활성 보통주 {len(corps)}개 기업")
    if not corps:
        logger.success("[collect] 신규 공시 없음 — 미러·감사만 수행")
        audit = _run_mirror_and_audit(days)
        _finish_run(run_id, "success", {"corps": 0, **archive_stats, **audit})
        return

    # ② 공시목록 동기화(force: 기존 기업의 신규 공시 재확인)
    r1 = sync_filings(corp_codes=corps, force=True)
    logger.info(f"[collect] ② 동기화 {r1.get('processed', 0)}개 기업 (API {r1.get('api_calls', 0)}콜)")

    # ③ 다운로드
    r2 = run_downloads(only_corp_codes=corps)
    logger.info(f"[collect] ③ 다운로드 완료 {r2.get('completed', 0)} / 실패 {r2.get('failed', 0)} / "
                f"스킵 {r2.get('skipped', 0)} (큐 {r2.get('total_queued', 0)})")

    # ══════════════════════════════════════════════════════════════════════
    #  확장 지점 (Phase 5) — 파싱·적재 재편입
    # ══════════════════════════════════════════════════════════════════════
    #  현재 데일리는 여기서 멈춘다. 아래는 **삭제한 게 아니라 조건 분기**이며,
    #  계층3 재설계가 끝나면 plist 에서 `--download-only` 를 빼는 것만으로 되살아난다.
    #
    #  되살릴 때 반드시 확인할 것 (docs/runbook_new_parser_pipeline_integration.md):
    #    ① **두 call site 모두** 배선 — 여기(메인)와 `--standardize-only` 재개 경로
    #    ② 소급 백필은 자동이 아니다 — download-only 기간에 받은 원문은 별도 재표준화
    #       (대상: `SELECT window_bgn, window_end FROM pipeline_runs WHERE mode='download_only'`)
    #    ③ 검증 — 회귀 테스트 + 원문 대조 + Gate B 무영향
    #
    #  ⚠ 상장폐지 확정 기업(delisting_status='confirmed')의 원문은 아카이브로 옮겨져
    #    raw_report 밖에 있다. 전량 재적재 시 **기존 DB 데이터를 보존하고 명시적으로
    #    스킵**해야 한다 — 조용히 빈 값으로 덮어쓰면 과거 시계열이 사라진다.
    # ══════════════════════════════════════════════════════════════════════
    if args.download_only:
        logger.info("[collect] --download-only — ④ 파싱·표준화 이하 전 단계 생략")
        audit = _run_mirror_and_audit(days)
        _finish_run(run_id, "success", {
            "corps": len(corps), "downloaded": r2.get("completed", 0),
            "failed": r2.get("failed", 0), **archive_stats, **audit})
        logger.success(f"[collect] 완료(download-only) — 기업 {len(corps)} · "
                       f"다운로드 {r2.get('completed', 0)} · 실패 {r2.get('failed', 0)}")
        return

    # ④ 파싱·표준화·분기·달력 (신규 기업만, 기업당 타임아웃)
    affected = collect.needs_standardize_corps(only=corps)
    logger.info(f"[collect] ④ 파싱·표준화 대상 {len(affected)}개 기업 (타임아웃 {args.timeout}초/기업)")

    # ④~④-5: 추출·정합화(extract/reconcile) → D&A → 계층2(xml) → 주식수전사, 배치 단위
    # (기본 50개사)로 즉시 완결(P1-2 — a mid-run kill used to leave a batch committed with
    # layer2 permanently missing). ★Phase 2로 std_v2 표준화 stage는 뺐다(D1-b) — std_v3는
    # 아래 ④-6이 채운다.
    agg = _run_standardize_batches(affected, args.timeout)

    logger.success(f"[collect] 완료 — 신규 {len(corps)}개 기업 · fact {agg.get('e_facts', 0):,} · "
                   f"타임아웃스킵 {agg.get('timeout', 0)} · 오류 {agg.get('errors', 0)}")

    # ④-4 계층2 전사(XBRL 원문 zip 경로) — own selector (P1-1): xbrl_zip-only corps never
    # appear in `affected` above (no xml file_type row), so they need their own pending list.
    xbrl_affected = collect.needs_xbrl_instance_corps(only=corps)
    _sync_xbrl_instance_lines(xbrl_affected)

    # ④-6 계층3 std_v3 — report_lines 갱신된 corp(xml ④-3 경로의 ok_corps + xbrl_zip ④-4
    # 경로의 xbrl_affected 합집합) 재빌드. ④-4 **직후** · ⑤ **직전**에 놓는다 — build_corp가
    # report_lines를 읽으므로 두 계층2 경로가 전부 끝난 뒤여야 xbrl_zip-only 기업이
    # 누락되지 않는다(std_v3_daily_wiring_plan_2026-08-30.md §1-4/§1-5).
    v3_corps = sorted(set(agg.get("ok_corps") or []) | set(xbrl_affected))
    v3_agg = _sync_std_v3(v3_corps)
    agg["std_v3_failed"] = v3_agg["failed"]

    # ④-7 달력정규화 calendar_v3 — std_v3(위 ④-6)가 그날 갱신한 corp만 재계산(비용 자동
    # 최소화). Gate B 비대상이라 agg에 실패목록을 합류시키지 않음(위 함수 docstring 참고).
    _sync_calendar_v3(v3_corps)

    # ⑤ DQ 게이트(Gate B+항등식) → ⑤-1 사업지표·분기반기 → ⑤-2 수주 → ⑤-3 원문 비재무 섹션.
    # 대상 = 오늘 ④ 기업 + ⑤를 거치지 못한 필링이 있는 기업(R355, pipeline_post_stage_done).
    _run_post_stages(agg, args, affected)

    # ⑥ valuation_daily matview 갱신(A4a) — 오늘 반영분(신규 재무·주가)까지 밸류에이션 뷰에 즉시 노출.
    _refresh_valuation_daily()

    # ④+ curated 키 재생성기 — 표준화 직후 전수 패턴 재스캔(§5-B, 위 함수 docstring 참고).
    _run_curated_key_scan()

    # ⑦ 미러 + 완전성 감사 (full 모드도 동일하게 수행)
    audit = _run_mirror_and_audit(days)
    _finish_run(run_id, "success", {"corps": len(corps), **archive_stats, **audit})


def _raise_on_sigterm(signum, frame):  # noqa: ARG001
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    # R350: a run that ends by exception, SIGTERM (launchd/kill) or Ctrl-C records failed/killed
    # instead of staying 'running'. SIGKILL cannot be caught — the next run marks it abandoned.
    import signal
    signal.signal(signal.SIGTERM, _raise_on_sigterm)
    try:
        main()
    except BaseException as exc:
        if _OPEN_RUN["id"] is not None:
            killed = isinstance(exc, (KeyboardInterrupt, SystemExit))
            _finish_run(_OPEN_RUN["id"], "killed" if killed else "failed",
                        {"error": f"{type(exc).__name__}: {exc}"})
        raise
