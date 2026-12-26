"""
보고서 수집·DB화 파이프라인 헬퍼 (수집 페이지용).

실행일 기준으로 최근 등록된 정기공시(사업/반기/분기)를 DART 날짜범위 조회로 효율적으로
탐지(전 기업 per-corp 스캔 회피)한 뒤, 기존 검증된 파이프라인을 그 기업들로 한정해 재사용:
  sync_filings(corp_codes) → run_downloads(only_corp_codes) → scripts/collect_new.py 의 계층2→std_v3→달력 단계(per corp).

DART list.json 은 corp_code 없이 bgn_de~end_de 로 전체 정기공시를 페이지네이션 조회 가능.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text

from collector.db import get_session


def collection_status() -> dict:
    """수집 대시보드 지표(읽기 전용)."""
    with get_session() as s:
        row = s.execute(text("""
            SELECT
              (SELECT max(filed_at) FROM filings) AS latest_filed,
              (SELECT count(*) FROM corporations WHERE is_active) AS active_corps,
              (SELECT count(*) FROM filings
                 WHERE report_type IN ('annual','half','quarter')) AS filings,
              (SELECT count(*) FROM download_tasks
                 WHERE status='completed' AND file_type='xml') AS downloaded,
              (SELECT count(*) FROM download_tasks
                 WHERE status IN ('pending','failed')) AS pending,
              -- 2026-09-01(fact_v2/std_v2 GC 트랙 §6-2): std_v2 는 Phase 2 이후 신규
              -- 쓰기가 없어(2026-08-30) 이 카운트가 정체됨 — 실제 파이프라인 산출물인
              -- v3 기준으로 전환.
              (SELECT count(DISTINCT corp_code) FROM std_financials_v3) AS std_corps
        """)).mappings().fetchone()
    return dict(row)


def refresh_universe() -> dict:
    """
    상장 유니버스(활성 보통주) 갱신 — KRX 상장 목록 기준으로 **신규 상장** 기업을 대상에
    추가(is_active=True)하고, 목록에서 빠진 기업(**상장폐지·제외**)을 비활성화(is_active=False).

    반환: sync_corporations() 결과(new_count/new_corps/deactivated/deactivated_corps 포함).
    ⚠ KRX(FinanceDataReader) + DART corpCode.xml 네트워크 조회가 있어 수십 초 걸릴 수 있음.
    """
    from collector.corp_collector import sync_corporations
    return sync_corporations()


def discover_recent_corps(days: int = 7) -> dict:
    """
    최근 `days` 일 DART 정기공시(pblntf_ty=A) 날짜범위 조회 → 우리 활성 보통주 중
    공시가 올라온 corp_code 목록. (corp_code 없이 list.json 페이지네이션)

    반환: {"corps": [corp_code...], "total_filings": N, "window": "bgn~end"}
    """
    from collector.dart_client import DartClient

    end = date.today()
    bgn = end - timedelta(days=max(1, days))
    bgn_s, end_s = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    client = DartClient()
    seen_corps: set[str] = set()
    total = 0
    page = 1
    try:
        while page <= 100:  # 안전 상한
            data = client._api_get_json("/list.json", {
                "bgn_de": bgn_s, "end_de": end_s, "pblntf_ty": "A",
                "page_no": page, "page_count": 100,
            })
            items = data.get("list", []) or []
            for it in items:
                cc = it.get("corp_code")
                if cc:
                    seen_corps.add(cc)
            total += len(items)
            total_page = int(data.get("total_page", 1) or 1)
            if page >= total_page or not items:
                break
            page += 1
    finally:
        client.close()

    with get_session() as s:
        active = {r[0] for r in s.execute(
            text("SELECT corp_code FROM corporations WHERE is_active")).fetchall()}

    return {
        "corps": sorted(seen_corps & active),
        "total_filings": total,
        "window": f"{bgn_s}~{end_s}",
    }


# 2026-12-26 (user decision): inactive (delisted) corps are never picked up again by the daily selectors. Purging their
# parsed rows also removes the "done" marks these selectors look for, so without this guard the next daily run loads
# everything back (2026-12-08: 1,024 filings of the corps purged on 2026-12-05).
_NOT_INACTIVE = """NOT EXISTS (SELECT 1 FROM corporations c
                      WHERE c.corp_code = f.corp_code AND c.is_active = FALSE)"""

_POST_PENDING_SQL = f"""
    SELECT DISTINCT f.corp_code, f.fiscal_year, f.report_type
    FROM filings f
    JOIN download_tasks dt ON dt.rcept_no = f.rcept_no
     AND dt.status = 'completed' AND dt.file_type = 'xml' AND dt.file_path IS NOT NULL
    WHERE f.report_type IN ('annual', 'half', 'quarter')
      AND NOT EXISTS (SELECT 1 FROM pipeline_post_stage_done d WHERE d.rcept_no = f.rcept_no)
      AND {_NOT_INACTIVE}
    ORDER BY f.corp_code
"""


def post_stage_pending(limit_corps: int | None = None) -> dict[str, set[tuple[int, str]]]:
    """R355: corp -> {(fiscal_year, report_type)} of downloaded filings whose corp has not been
    through the daily post stages (⑤) since the filing arrived. Independent of std_v3, so a run
    that died after ④ or an out-of-band std rebuild no longer hides a filing from ⑤.
    `limit_corps` bounds one run's catch-up (corp_code order; the rest waits for the next run)."""
    out: dict[str, set[tuple[int, str]]] = {}
    with get_session() as s:
        for r in s.execute(text(_POST_PENDING_SQL)).fetchall():
            if r.corp_code not in out and limit_corps is not None and len(out) >= limit_corps:
                break
            out.setdefault(r.corp_code, set()).add((int(r.fiscal_year), r.report_type))
    return out


def db_now_utc():
    """Naive UTC timestamp, comparable with download_tasks.created_at (written in UTC)."""
    with get_session() as s:
        return s.execute(text("SELECT (now() AT TIME ZONE 'UTC')::timestamp")).scalar()


def mark_post_stage_done(corps: list[str], downloaded_before) -> int:
    """R355: mark every completed regular filing of `corps` whose download task existed at
    `downloaded_before` (the post-stage selection time) as done."""
    if not corps:
        return 0
    with get_session() as s:
        n = s.execute(text("""
            INSERT INTO pipeline_post_stage_done (rcept_no, corp_code)
            SELECT DISTINCT f.rcept_no, f.corp_code
            FROM filings f
            JOIN download_tasks dt ON dt.rcept_no = f.rcept_no
             AND dt.status = 'completed' AND dt.file_type = 'xml' AND dt.file_path IS NOT NULL
            WHERE f.corp_code = ANY(:c) AND f.report_type IN ('annual', 'half', 'quarter')
              AND dt.created_at <= :t
            ON CONFLICT (rcept_no) DO NOTHING
        """), {"c": list(corps), "t": downloaded_before}).rowcount
        s.commit()
    return n


def needs_standardize_corps(only: list[str] | None = None) -> list[str]:
    """
    다운로드(xml completed)는 됐지만 그 (fy, 기간)이 아직 std_v3 에 없는 기업 = 표준화 대상.
    only 지정 시 그 corp 들로 한정.

    ★2026-08-30(D0, std_v3_daily_wiring_plan_2026-08-30.md) — std_financials_v2 →
    std_financials_v3 로 전환. 실측(같은 문서 D0): 대상 corp 1,315(v2 기준) → 1,336
    (v3 기준), 순증 +21개사뿐(대부분 pre-2015 백로그가 v2·v3 양쪽에 이미 있던 것) —
    "v3 결측이 쏟아진다"는 우려는 반증됐다. 이 전환의 부수 이득은 self-healing: 셀렉터가
    v3 기준이면 데일리가 건드리는 기업마다 v3 결측을 스스로 메운다.
    """
    # R356: a filing first loaded from the web-viewer print whose main XML arrived later carries
    # download_tasks.layer2_reload_pending. Its period is already in std_v3 and its layer 2 is not
    # empty, so the two conditions below never pick it — and the main daily path limits `only` to
    # today's filers, so the corp stayed on the viewer print for good (335 filings 2026-10-23..11-17,
    # DS단석/사조산업/도화엔지니어링 2026 Q3 with no separate statements). Flagged corps are
    # selected regardless of `only`.
    only_clause = "f.corp_code = ANY(:only) AND" if only else ""
    sql = f"""
        SELECT DISTINCT f.corp_code
        FROM filings f
        JOIN download_tasks dt ON dt.rcept_no = f.rcept_no
         AND dt.status='completed' AND dt.file_type='xml' AND dt.file_path IS NOT NULL
        WHERE f.report_type IN ('annual','half','quarter')
          AND {_NOT_INACTIVE}
          AND (
            COALESCE(dt.layer2_reload_pending, FALSE)
            OR ({only_clause} (
            NOT EXISTS (
              SELECT 1 FROM std_financials_v3 s
              WHERE s.corp_code=f.corp_code AND s.fiscal_year=f.fiscal_year
                AND s.fiscal_period=f.fiscal_period)
            -- ★2026-10-03: 이미 표준화된 기간의 [기재정정] 등은 위 조건에 안 걸려 계층2 에
            -- 영영 안 실렸다(첫 catch-up 에서 78건). 최근 30일 안에 받았는데 계층2 가 0행인
            -- 필링의 기업도 대상에 넣는다(dq_assertions.daily_body_load 와 같은 기준).
            OR (dt.created_at > CURRENT_DATE - 30 AND f.fiscal_year >= 2015
                AND NOT EXISTS (SELECT 1 FROM report_lines r WHERE r.rcept_no = f.rcept_no)
                AND NOT EXISTS (SELECT 1 FROM note_lines n WHERE n.rcept_no = f.rcept_no))
          ))
          )
        ORDER BY f.corp_code
    """
    params = {"only": only} if only else {}
    with get_session() as s:
        rows = s.execute(text(sql), params).fetchall()
    return [r[0] for r in rows]


def needs_xbrl_instance_corps(only: list[str] | None = None) -> list[str]:
    """
    XBRL instance zip(`download_tasks.file_type='xbrl_zip'`, OpenDART `[014]` 폴백)으로
    받은 필링은 아직 계층2에 전사되지 않은 기업 = ④-4 대상.

    `needs_standardize_corps()`와 별도 predicate다 — xbrl_zip 필링은 xml 원문이 없어
    file_type='xml' 조건에 걸리지 않고, 따라서 그 셀렉터가 만드는 std_v2 표준화 대상에도
    영원히 포함되지 않는다(P1-1, docs/plans/handoff_next_session_2026-08-19.md §4).
    Mirrors `collector/xbrl_instance_lines_sync.py::_TARGETS_SQL` completion predicate
    (`report_lines.unit_source='xbrl'`), scoped to "which corps still have pending work"
    the same way `scripts/backfill_xbrl_instance_lines_2026-08-18.py::_PENDING_CORPS_SQL` is.
    """
    clause = "AND f.corp_code = ANY(:only)" if only else ""
    sql = f"""
        SELECT DISTINCT f.corp_code
        FROM download_tasks dt
        JOIN filings f ON f.rcept_no = dt.rcept_no
        WHERE dt.status='completed' AND dt.file_type='xbrl_zip' AND dt.file_path IS NOT NULL
          AND f.fiscal_year >= 2015 {clause}
          AND {_NOT_INACTIVE}
          AND dt.viewer_xml_path IS NULL
          AND NOT EXISTS (
            SELECT 1 FROM report_lines r
            WHERE r.rcept_no = dt.rcept_no AND r.unit_source = 'xbrl')
        UNION
        -- 2026-10-10 (docs/plans/viewer_xml_source_policy_2026-10-10.md): web-viewer print of a
        -- filing without a main XML, not loaded from it yet (scoped like above) or flagged for a
        -- reload (any corp — the flag is set by a pending retry that may not be in today's list)
        SELECT DISTINCT f.corp_code
        FROM download_tasks dt
        JOIN filings f ON f.rcept_no = dt.rcept_no
        WHERE dt.viewer_xml_path IS NOT NULL
          AND {_NOT_INACTIVE}
          AND NOT (dt.status = 'completed' AND dt.file_type = 'xml')
          AND f.fiscal_year >= 1999        -- viewer_source.VIEWER_FY_MIN
          AND (COALESCE(dt.layer2_reload_pending, FALSE)
               OR (TRUE {clause} AND NOT EXISTS (
                     SELECT 1 FROM report_lines r WHERE r.rcept_no = dt.rcept_no
                     AND r.unit_source IS DISTINCT FROM 'xbrl')))
        ORDER BY 1
    """
    params = {"only": only} if only else {}
    with get_session() as s:
        rows = s.execute(text(sql), params).fetchall()
    return [r[0] for r in rows]
