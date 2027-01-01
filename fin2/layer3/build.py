"""Layer 3 std_v3 builder (L3-3).

Assembles `std_financials_v3` rows from report_lines (Layer 2) via combine_full,
persisting the direct-mapped metrics plus provenance (source filings, 기재정정
반영 표시, basis fallback, held conflicts).

Grain: (corp_code, fiscal_year, fiscal_period, statement_type=basis). Idempotent
per row (delete-then-insert of the (corp, fy, period, basis) key). Scope of this
prototype = DIRECT_MAP metrics; additive/derived (D&A/EBITDA/debt/capex) later.
"""
from __future__ import annotations

import calendar
from datetime import date

from sqlalchemy import text, delete

from collector.models import StdFinancialV3, ExtendedFactV3
from fin2.extract.ifrs_evidence import resolve_std_v3_is_ifrs
from fin2.layer3.combine import (combine_full, select_canonical_rcepts,
                                 build_merged_lines, period_no_consolidated_fs,
                                 R359_FY_MIN)
from fin2.layer3.expense_sign import normalize_expense_signs
from fin2.standardize.rules import validate_equations

_VALUE_COLS = (
    "total_assets current_assets cash receivables inventory ppe intangibles "
    "total_liabilities current_liabilities short_term_debt long_term_debt "
    "total_equity controlling_equity retained_earnings trade_payables "
    "revenue cogs gross_profit sga rd_expense operating_income interest_expense "
    "ebt tax_expense net_income controlling_ni cfo cfi cff dividends_paid "
    # enrichment (v3-native): combine 이 산출.
    #   · capex/fcf/net_debt            (2026-07-25)
    #   · depreciation/amortization/da_total/ebitda (2026-07-28, 주석 소스 — fin2/layer3/note_da.py)
    # shares_out 은 여전히 별도 백필 필요(계층2 신설 대상, Phase 2). data_quality/period_end 는
    # _VALUE_COLS 에 안 넣고 build_corp 에서 row 에 직접 대입한다(아래 참고, Phase 1 2026-08-09).
    #   · lease_liability/borrowings_proceeds/borrowings_repaid (P1A, 2026-09-03, v2 파리티
    #     마지막 3컬럼) — rule_additive_lease/rule_additive_borrowings 로 산출.
    # ★이 목록에 없는 컬럼은 combine 이 값을 내도 **테이블에 안 들어간다**.
    "capex fcf net_debt depreciation amortization da_total ebitda "
    "lease_liability borrowings_proceeds borrowings_repaid"
).split()


# ★2026-10-03 — v2 체인(fin2/standardize/build.py) 삭제로 옮겨온 헬퍼. 로직은 그대로다.
# 회계기간별 FY 말일로부터의 개월 수(분기말 도출용).
_FP_MONTHS_BEFORE_FY_END = {"FY": 0, "Q4": 0, "Q3": 3, "H1": 6, "Q2": 6, "Q1": 9}


def _period_end(session, corp_code: str, fiscal_year: int, fiscal_period: str,
                rcept: str | None = None) -> date | None:
    """period_end. **① 원문 filing 의 period_end_date(권위) → ② 기업 결산월로 도출 → ③ None.**

    ★ 2026-07-17(F6) — '12월 가정' 제거 + 비12월 결산 오산 교정:

    구버전은 filing 이 없으면 `_FP_MONTH_DAY` 로 **H1=6/30 · Q1=3/31 을 하드코딩**하고, FY 는
    `fiscal_month or 12` 로 **결산월을 모르면 12월이라고 가정**했다. 둘 다 틀렸다:

      · 비12월 결산 기업에서 하드코딩은 **실제와 다르다**(실측: 권위값과 비교해 결산월 3월사
        2,116행 중 **1,827행 불일치**, 6월사 1,978중 1,588 불일치). 3월 결산사의 H1 은 6/30 이
        아니라 **9/30** 이다.
      · 결산월 미상인데 12월로 가정하면 그건 데이터가 아니라 추측이다.

    대신 **회사가 신고한 결산월(corporations.fiscal_month)** 과 분기의 정의로 도출한다 —
    FY 말일에서 {FY:0, Q3:3, H1:6, Q1:9}개월 뒤로 물린 달의 말일. 이 규칙은 실측으로 검증했다
    (결산월 3·6·9월사 전 기간에서 권위값과 일치). 결산월이 없으면 **도출하지 않고 None**.

    ①이 99.14%(filings.period_end_date 보유율)를 덮고, ②는 주로 비교컬럼 파생행(rcept 없음,
    31,064행)에 쓰인다.
    """
    if rcept:
        pe = session.execute(text(
            "SELECT period_end_date FROM filings WHERE rcept_no=:r"), {"r": rcept}).scalar()
        if pe:
            return pe

    off = _FP_MONTHS_BEFORE_FY_END.get(fiscal_period)
    if off is None:
        return None
    fm = session.execute(text(
        "SELECT fiscal_month FROM corporations WHERE corp_code=:c"), {"c": corp_code}).scalar()
    if not fm:
        return None      # 결산월 미상 → 추측하지 않는다(구버전은 12월로 가정했다)
    try:
        # FY 말일(fiscal_year, fm)에서 off 개월 뒤로 → 그 달의 말일
        total = fiscal_year * 12 + (fm - 1) - off
        y, m = divmod(total, 12)
        return date(y, m + 1, calendar.monthrange(y, m + 1)[1])
    except Exception:  # noqa: BLE001
        return None


def _future_guard(dq: int, period_end) -> int:
    """미래 period_end(아직 끝나지 않은 기간)= 실제 데이터 불가 → DQ3 격리(소비계층 배제).
    합성/시드나 기간 오라벨로 period_end 가 오늘 이후인 행 방어."""
    return 3 if (period_end is not None and period_end > date.today()) else dq


def _dq_cross_year_v3(session, corp_code: str, basis: str, col: dict) -> int:
    """Cross-year outlier check, ported for std_financials_v3 from
    fin2/standardize/build.py::_dq_cross_year (200x median → DQ3, 30x → DQ2).

    std_v3 has no `version`/`is_stub` columns (unlike std_v2) — key is just
    corp_code + statement_type(basis) + fiscal_period='FY'. Within one build_corp
    call, periods are processed in ascending fiscal_year order in the same session,
    so by the time year Y is checked, prior years' data_quality (this call, this
    session) is already flushed and visible to this raw-SQL SELECT.
    """
    dq = 1
    ratios: dict[str, float] = {}
    for c in ("revenue", "total_assets"):
        nv = col.get(c)
        if not nv or nv <= 0:
            continue
        med = session.execute(text(f"""
            SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {c})
            FROM std_financials_v3
            WHERE corp_code=:cc AND statement_type=:st AND fiscal_period='FY'
              AND {c}>0 AND data_quality<3
        """), {"cc": corp_code, "st": basis}).scalar()
        if med and med >= 1_000_000_000:
            ratios[c] = nv / med
    lim_err, lim_warn = 200, 30
    for c, ratio in ratios.items():
        if ratio > lim_err or ratio < 1.0 / lim_err:
            if c == "revenue" and _r339_low_revenue_is_real(ratio, ratios.get("total_assets")):
                dq = max(dq, 2)
                continue
            return 3
        if ratio > lim_warn or ratio < 1.0 / lim_warn:
            dq = max(dq, 2)
    return dq


# R339 (2026-11-18, layer 3 DQ): a FY revenue more than 200x BELOW the corp's median is a real
# business change, not a parse error, when total assets stay within 30x of their own median:
# a holding company after a spin-off (경동인베스트 2017), a first fiscal year of a few days
# (폰드그룹 2023, 12/28-12/31), a pre-revenue biotech. Such a row is a warning (DQ2), not
# quarantined (DQ3). An upward outlier (possible x1000 unit error) and a row without an assets
# median stay DQ3.
_R339_LOW_REVENUE_ASSETS_NORMAL = True
_R339_ASSETS_LIMIT = 30


def _r339_low_revenue_is_real(rev_ratio: float, assets_ratio: float | None) -> bool:
    if not _R339_LOW_REVENUE_ASSETS_NORMAL or assets_ratio is None:
        return False
    if rev_ratio >= 1.0:
        return False
    return 1.0 / _R339_ASSETS_LIMIT <= assets_ratio <= _R339_ASSETS_LIMIT


def _select_shares_out(session, corp: str, fy: int, period: str, src: dict,
                       column: str = "shares_out") -> int | None:
    """shares_out 정본선택 (Phase 2, 2026-08-09 — 계층2 신설, report_shares_outstanding 조인
    전용, 원문 직접 read 없음: architecture-report-read-layer2-only 준수).

    ① 이 (fy, period) 의 재무제표 정본 filing(src — select_canonical_rcepts 결과)과 **같은
       rcept**에서 보고된 주식수를 우선한다 — 같은 filing 이 낸 숫자끼리 provenance 가
       일관된다. ② 못 찾으면(그 filing 이 섹션 자체를 안 담았거나 파싱 실패) 이 corp+fy+period
       를 보고한 아무 filing 에서나 **가장 최근(rcept_no 최대) 값**으로 폴백 — 여러 filing 이
       같은 기간을 다르게 보고할 때(기재정정 등) 최신 정정을 우선한다는 원칙과 일치.
    """
    if column not in ("shares_out", "float_shares"):
        raise ValueError(f"_select_shares_out: unsupported column {column!r}")
    cols = "shares_out, treasury_shares, float_shares, source_ref"
    primary = (src.get("BS") or src.get("IS") or src.get("CF")) if src else None
    row = None
    if primary:
        row = session.execute(text(
            f"SELECT {cols} FROM report_shares_outstanding WHERE rcept_no=:r"),
            {"r": primary}).first()
        if row is not None and not _shares_value(row, column):
            row = None
    if row is None:
        row = session.execute(text(f"""
            SELECT {cols} FROM report_shares_outstanding
            WHERE corp_code=:c AND fiscal_year=:y AND fiscal_period=:p AND {column} IS NOT NULL
            ORDER BY rcept_no DESC LIMIT 1
        """), {"c": corp, "y": fy, "p": period}).first()
    return _shares_value(row, column) if row is not None else None


_LABEL_ISSUED_TO_DATE = "현재까지 발행한 주식의 총수"


def _shares_value(row, column: str) -> int | None:
    """R334-b (2026-11-18, layer 3): when Ⅳ 발행주식의 총수 was printed blank and the reader fell back
    to Ⅱ (issued to date, before reductions Ⅲ), Ⅱ is not the issued count once shares were retired.
    If Ⅴ treasury and Ⅵ float of the same table are both known and do not add up to it, the issued
    count is Ⅴ + Ⅵ (the table's own identity Ⅵ = Ⅳ − Ⅴ). 엘컴텍 2015 Q1: Ⅱ 271,384,859,
    Ⅲ 188,717,340 (감자), Ⅳ '-', Ⅵ 82,667,519 -> 82,667,519."""
    shares_out, treasury, flt, source_ref = row
    if column == "float_shares":
        return flt
    # Guard: Ⅳ = Ⅱ − Ⅲ can never exceed Ⅱ. A larger Ⅴ + Ⅵ means Ⅴ or Ⅵ was misread
    # (SDN 2016 H1: Ⅴ read equal to Ⅵ) and the printed fallback is kept.
    if (source_ref == _LABEL_ISSUED_TO_DATE and treasury is not None and flt
            and treasury + flt < shares_out):
        return treasury + flt
    return shares_out


def _periods(session, corp: str, year_min: int):
    """Distinct (fiscal_year, fiscal_period) this corp has report_lines for."""
    rows = session.execute(text("""
        SELECT DISTINCT report_fiscal_year, report_fiscal_period
        FROM report_lines
        WHERE corp_code=:c AND report_fiscal_year >= :ym
        ORDER BY 1, 2
    """), {"c": corp, "ym": year_min}).fetchall()
    return [(int(r[0]), r[1]) for r in rows]


_STATEMENT_ANCHOR_COLS = ("total_assets", "total_liabilities", "total_equity", "revenue",
                          "operating_income", "net_income", "cfo", "cfi", "cff")


# First fiscal year of the verified range (2015+ -> 2014+, user decision 2026-12-06). With 2015 as the
# default a rebuild skipped FY2014: 691 corps had FY2014 rows older than their FY2015 rows (2027-01-01).
DEFAULT_YEAR_MIN = 2014


def build_corp(session, corp: str, year_min: int = DEFAULT_YEAR_MIN,
               bases=("consolidated", "separate")) -> int:
    """Build std_v3 rows for one corp. Returns number of rows written."""
    n = 0
    for fy, period in _periods(session, corp, year_min):
        # build the (basis-independent) delta-patch merge + source filings ONCE per period,
        # reuse across both bases (halves report_lines queries in the full build).
        merged = build_merged_lines(session, corp, fy, period)
        if not merged:
            continue
        src = select_canonical_rcepts(session, corp, fy, period)
        for basis in bases:
            col, conflicts, prov = combine_full(session, corp, fy, period, basis,
                                                merged=merged)
            # ★R63 (2026-09-02): delete-then-*maybe*-insert, not delete-only-if-insert.
            # `col` can now legitimately end up empty not because this basis has
            # nothing to report (the pre-existing meaning of "if not col: continue"),
            # but because everything combine_full() found WAS report_lines data —
            # just all of it flagged as a stale reprint (_stale_annual_reprint_
            # table_seqs) or a summary-table leak (bracket-label guard) and correctly
            # dropped. A prior build_corp() run may have already written a row here
            # from the old (pre-R63) wrong-but-non-null value; leaving the delete
            # gated behind `if not col: continue` (as before) would leave that stale
            # row untouched forever on a rebuild — silently defeating the whole point
            # of the R63 exclusion. The delete must run whenever this (corp, fy,
            # period, basis) key was considered at all, matching this function's own
            # documented idempotency contract ("delete-then-insert of the key").
            session.execute(
                delete(StdFinancialV3).where(
                    StdFinancialV3.corp_code == corp,
                    StdFinancialV3.fiscal_year == fy,
                    StdFinancialV3.fiscal_period == period,
                    StdFinancialV3.statement_type == basis,
                )
            )
            session.execute(
                delete(ExtendedFactV3).where(
                    ExtendedFactV3.corp_code == corp,
                    ExtendedFactV3.fiscal_year == fy,
                    ExtendedFactV3.fiscal_period == period,
                    ExtendedFactV3.statement_type == basis,
                )
            )
            if not col:
                continue  # nothing left to insert (missing / other-basis only / all-stale)
            # R359: no statement figure at all (only note-derived D&A / share counts) — do not write
            # a row that looks like statements for this basis (오늘이엔엠 2015Q1 separate, whose
            # printed separate statements layer 2 did not read, used to get a consolidated copy)
            # (FY2015+ only, like R359 itself: 459 such pre-2015 rows are left for the pre-2015 reload)
            if fy >= R359_FY_MIN and not any(col.get(c) is not None for c in _STATEMENT_ANCHOR_COLS):
                continue
            if basis == "separate":
                # Separate financial statements have no non-controlling interest —
                # controlling_ni is always net_income by accounting definition, so
                # force it regardless of whether it's NULL or mis-mapped (e.g. a
                # capital-line 'owners' equity' value). Ported from v2's
                # fin2/standardize/rules.py::rule_controlling_ni_fill.
                ni = col.get("net_income")
                if ni is not None and col.get("controlling_ni") != ni:
                    col["controlling_ni"] = ni
            # R221: expenses printed in parentheses → positive-expense convention, proven
            # by IS identities only (fin2/layer3/expense_sign.py).
            normalize_expense_signs(col)
            row = StdFinancialV3(
                corp_code=corp, fiscal_year=fy, fiscal_period=period,
                statement_type=basis,
                source_rcepts=src or None,
                amended_cols=prov["amended_cols"] or None,
                amend_chain=prov["amend_chain"] or None,
                basis_fallback=prov["basis_fallback"],
                conflicts={k: [c["value"] for c in v] for k, v in conflicts.items()} or None,
                industry_lines=prov.get("industry_lines"),
                unit_overrides=prov.get("unit_overrides"),
                da_source=prov.get("da_source"),
            )
            for c in _VALUE_COLS:
                if c in col:
                    setattr(row, c, col[c])
            # data_quality/period_end (Phase 1, 2026-08-09): ported from std_v2's
            # standardize_corp — see docs/plans/std_v3_dq_shares_period_backfill_plan_2026-08-09.md §3.1/3.2.
            dq = validate_equations(col)
            if period == "FY":
                dq = max(dq, _dq_cross_year_v3(session, corp, basis, col))
            period_end = _period_end(session, corp, fy, period,
                                     src.get("BS") or src.get("IS") or src.get("CF") if src else None)
            dq = _future_guard(dq, period_end)
            row.data_quality = dq
            row.period_end = period_end
            row.shares_out = _select_shares_out(session, corp, fy, period, src)
            # R225: valuation share count = 유통주식수 (Ⅵ, treasury excluded), same selection.
            row.float_shares = _select_shares_out(session, corp, fy, period, src,
                                                  column="float_shares")
            # is_ifrs(2026-09-08, docs/plans/is_ifrs_v3_design_2026-09-08.md) — source_rcepts
            # 의 filings.ifrs_evidence(Layer2 적재 시 fin2/extract/ifrs_evidence.py 가 캐싱)를
            # 모아 판정. 연도 추측 없음(증거 없으면 NULL, 이전엔 컬럼 자체가 없어
            # standard_financials 뷰가 TRUE 상수로 채웠었다).
            row.is_ifrs = resolve_std_v3_is_ifrs(session, src)
            # consolidation_status(2026-09-13, docs/plans/consolidation_scope_
            # confirmation_design_2026-09-13.md, Track 1) — basis_fallback 행에서만
            # 의미가 있다. Track 1은 "2. 연결재무제표" 섹션 원문증거라 basis='consolidated'
            # 방향에만 적용(separate 쪽 폴백은 이번 스코프 밖, NULL로 남김 — §3 결정).
            # 증거 없으면 짐작하지 않고 'fallback_unconfirmed'(파서결함일 수도 있는
            # 결측 큐 후보)로 남긴다.
            if basis == "consolidated":
                if prov["basis_fallback"]:
                    # R359: every filing of the period (same test as the fallback itself)
                    confirmed = period_no_consolidated_fs(session, corp, fy, period)
                    row.consolidation_status = ("no_subsidiary_confirmed" if confirmed
                                                else "fallback_unconfirmed")
                else:
                    row.consolidation_status = "consolidated"
            session.add(row)
            n += 1

            # extended_financials v3 (2026-09-01, docs/plans/extended_financials_v3_
            # label_based_design_2026-09-01.md §3-2/3-3): DIRECT_MAP 밖 확장 캐노니컬
            # (combine_full()이 이미 계산해 prov["extended"]로 노출) 을 나란히 upsert.
            # StdFinancialV3 와 같은 (corp,fy,period,basis) delete-then-insert 단위
            # (delete는 위로 이동 — R63 코멘트 참고).
            exact_of = prov.get("extended_exact", {})
            for canon, value in prov.get("extended", {}).items():
                session.add(ExtendedFactV3(
                    corp_code=corp, fiscal_year=fy, fiscal_period=period,
                    statement_type=basis, canonical_account=canon, amount_won=value,
                    amount_exact=exact_of.get(canon),  # R212 fractional EPS, else NULL
                ))
    return n
