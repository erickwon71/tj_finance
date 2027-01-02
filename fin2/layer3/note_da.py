"""계층3 D&A 소스 — note_lines 에서 D&A canonical 을 뽑는다.

계층3 의 본체(combine)는 본문(report_lines)만 읽는다. 그런데 D&A 는 본문 CF 에 없는
기업이 많아 **주석이 실질 소스**다. 이 모듈이 주석 쪽 공급을 담당해, combine 이 기존
표준화 규칙(rule_additive_da → rule_derive_ebitda)에 그대로 태울 수 있는
canonical dict 를 돌려준다.

체인은 계층3 공통 해석 계층을 그대로 쓴다(항목별 전용 추출기를 만들지 않는다):
    ②note_topics.map_topic  → 어느 주석인가
    ③note_periods           → 어느 셀이 당기인가
    ④note_labels            → 어떤 계정인가

★기간 — FY + interim(2026-07-29 확장)
    처음에는 FY 만 대상으로 했다. interim 주석 표는 한 기간 안에서 열이 '3개월'(당해 분기)과
    '누적'(기초~현재)로 갈려 어느 쪽인지 알 수 없었기 때문이다.
    계층2 가 col_label 을 전사하면서 이 구분이 가능해졌다:
        col0 '…>3개월' 감가상각비   837,708,000,000
        col1 '…>누적'  감가상각비 1,656,460,000,000   ← std_financials interim = 누적
    → interim 은 prefer_cumulative=True 로 누적 열을 고른다. 누적 열을 못 찾으면
      값을 만들지 않는다(추측 금지).

★정정공시 — 반드시 단일 rcept 로 고정
    원본+정정이 함께 잡히면 값이 **정확히 2배**가 된다(실측). 호출측이 canonical rcept 를
    넘기게 강제한다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from types import SimpleNamespace
from typing import Optional

from sqlalchemy import text

from parser.common.note_labels import (
    AMORTIZATION, DA_COMBINED, DEPRECIATION, DEPRECIATION_ROU, classify_da_label,
    is_da_transfer, is_grant_offset,
)
from parser.common.note_periods import resolve_periods
from parser.common.note_topics import (CASH_FLOW, DA_SOURCE_BROAD, DA_SOURCE_COMPONENT,
                                       DA_SOURCE_PRIORITY, EXPENSE_BY_NATURE, SGA, map_topic)

# ★R231(2026-10-11, 사용자 결정 A): D&A = **현금흐름표 조정 금액** 기준. 비용의 성격별 분류와
#   현금흐름 조정은 같은 보고서 안에서도 금액이 다르고(자본화 감가상각·사용권자산 포함 여부 등,
#   실측 JW중외제약 2019 연결 14,148,486,000 vs 12,573,022,000 + 1,937,197,000) 보고서 안에서
#   맞출 근거가 없다 → 정의를 하나로 정한다. EBITDA·FCF 는 현금 기준 지표라 현금흐름 조정을 먼저.
_BROAD_ORDER = [CASH_FLOW] + [t for t in DA_SOURCE_BROAD if t != CASH_FLOW]
DA_SOURCE_NAME = {CASH_FLOW: "cf_note", EXPENSE_BY_NATURE: "nature_note", SGA: "sga_note"}

_ROWS_SQL = text(
    """
    -- ★F3(2026-07-31): 주석 제목(section_path)이 **표 단위**라 `report_tables` 로 옮겨졌다.
    --   행마다 반복하던 33 B × 2.2억 행(6.4 GB)을 없앤 것이라, 여기서는 표 키로 조인해 읽는다.
    --   조인 키는 함수종속이 측정된 (rcept_no, statement, basis, table_seq) 그대로다.
    SELECT rt.section_path, n.table_seq, n.row_order, n.col_index, n.col_label,
           n.label_raw, n.value_won
    FROM note_lines n
    LEFT JOIN report_tables rt
           ON rt.rcept_no = n.rcept_no AND rt.statement = 'note'
          AND rt.basis = n.basis AND rt.table_seq = n.table_seq
    WHERE n.rcept_no = :rcept
      AND n.basis = :basis
      AND n.statement = 'note'
      AND n.value_won IS NOT NULL
      -- ★F2 가드(2026-07-31): 계층2 가 헤더 규칙에 걸린 행을 **버리지 않고 전사**하게 됐다.
      --   그 행은 대개 진짜 열 헤더('당기말'·'제 72 기')라 D&A 합산에 섞이면 오염이다.
      --   행이 기간축인 표에서만 실데이터인데, 그 판단은 이 쿼리가 아니라 note_periods 가
      --   '기간라벨' hint 를 신호로 쓰는 쪽에서 한다. 기본은 제외.
      AND n.header_hint IS NULL
    -- R451: the first section of a topic wins, so the order must be the printed one. Without it a filing that also carries
    -- the prior year's notes answered with whichever set the database returned first (JB금융지주 2025 H1: 96.2B, not 50.7B).
    ORDER BY n.table_seq, n.row_order, n.col_index, n.id
    """
)


class _Row:
    # col_label 은 기간 판정(note_periods 의 COL_LABEL 규칙)에 쓰인다 — 빠뜨리면
    # 헤더가 DB 에 있어도 계층3 가 못 보고 위치 추측으로 돌아간다.
    __slots__ = ("table_seq", "col_index", "col_label", "label_raw",
                 "value_won", "row_order")

    def __init__(self, r):
        self.table_seq = r.table_seq
        self.col_index = r.col_index
        self.col_label = getattr(r, "col_label", None)
        self.label_raw = r.label_raw
        self.value_won = r.value_won
        self.row_order = r.row_order


# R543 (2027-01-02, user approved, docs/plans/da_nature_table_by_content_2027-01-02.md): an expense-by-nature table filed under another
# note heading ('23. 영업이익', or the heading of the note before it) is recognised by its rows and proved by its total.
_R543_NATURE_BY_CONTENT = True
_R543_TOLERANCE = 0.01
_INVENTORY_ROW = re.compile(r"재고자산의?변동|재고자산의?증감|원재료|원부재료|상품의?매입|상품및원재료|제품(?:과|및)재공품|제품,?재공품"
                            r"|상품의?(?:판매|변동)|저장품")
_PAY_ROW = re.compile(r"급여|인건비|종업원")
_TOTAL_ROW = re.compile(r"^(?:합계|총계|계|소계|성격별비용합계|비용합계|영업비용합?계?|매출원가(?:및|와|,)판매비와?(?:및)?(?:일반)?관리비(?:의?합계)?"
                        r"|총?영업비용|성격별비용)$")
_NATURE_TITLE = "비용의 성격별 분류"
_ROW_FIELDS = ("table_seq", "row_order", "col_index", "col_label", "label_raw", "value_won")


def _nature_by_content(rows, period: str, opex: int) -> dict[str, int]:
    """R543: D&A of the expense-by-nature table that sits under another heading, or {}. `opex` = revenue - operating income of
    the same slot; the table's current total (cumulative for interim) must equal it within 1%."""
    tables: dict[int, list] = defaultdict(list)
    for r in rows:
        tables[r.table_seq].append(r)
    best = None
    for seq in sorted(tables):
        trows = tables[seq]
        if map_topic(trows[0].section_path) in (CASH_FLOW, EXPENSE_BY_NATURE):
            continue
        labels = {re.sub(r"\s+", "", r.label_raw or "") for r in trows}
        if not (any(_INVENTORY_ROW.search(x) for x in labels) and any(_PAY_ROW.search(x) for x in labels)
                and any(classify_da_label(x) for x in labels)):
            continue
        total, parts = [], 0
        for c in resolve_periods([_Row(r) for r in trows], prefer_cumulative=period != "FY", total_column=True):
            if c.period_rank != 0:
                continue
            if _TOTAL_ROW.match(re.sub(r"\s+|\(.*?\)", "", c.label_raw or "")):
                total.append(abs(c.value_won))
            else:
                parts += c.value_won
        err = min((abs(v / opex - 1) for v in total + [parts] if v), default=None)
        if err is None or err > _R543_TOLERANCE or (best is not None and err >= best[0]):
            continue
        named = [SimpleNamespace(section_path=_NATURE_TITLE, **{k: getattr(r, k, None) for k in _ROW_FIELDS}) for r in trows]
        got, _ = _pick(named, period)
        if _is_complete(got):
            best = (err, got)
    return best[1] if best else {}


def note_da_canonicals(
    session, rcept_no: str, basis: str, period: str = "FY", with_source: bool = False, opex: Optional[int] = None
):
    """주석에서 당기 D&A canonical 을 뽑는다. DB(`note_lines`+`report_tables`)에서 읽는다.

    Returns:
        {"note.depreciation": …, "note.rou_depreciation": …, "note.amortization": …,
         "note.da_total": …} 중 확보된 것만. 소스가 없으면 빈 dict.
    """
    if not rcept_no or period not in ("FY", "H1", "Q1", "Q3"):
        return ({}, None) if with_source else {}
    rows = session.execute(
        _ROWS_SQL, {"rcept": rcept_no, "basis": basis}
    ).fetchall()
    if not rows:
        return ({}, None) if with_source else {}
    return _note_da_canonicals_from_rows(rows, period, with_source=with_source, opex=opex)


def _note_da_canonicals_from_rows(rows, period: str = "FY", with_source: bool = False, opex: Optional[int] = None):
    """`note_da_canonicals`의 핵심 로직 — DB 를 거치지 않고 이미 손에 든 행 목록에서 계산한다
    (2026-08-08, T3.6). `rows`는 `.section_path/.table_seq/.row_order/.col_index/.col_label/
    .label_raw/.value_won`를 노출하는 객체 목록이면 된다 — SQL 결과 행(`_ROWS_SQL`)도,
    `fin2/extract/report_lines.py::extract_report_lines`가 메모리에서 돌려주는
    `ReportLineRow`(statement='note'로 필터링한 것)도 그대로 쓸 수 있다. 이 분리 덕분에
    DB 백필 전에도 "고친 코드로 재추출하면 어떻게 나오는가"를 raw XML 재파싱만으로 검증할
    수 있다(백필 없이 note_lines 를 갱신할 필요가 없다).

    with_source=True 면 (canonicals, 출처) — 출처는 DA_SOURCE_NAME 값 또는 'component_note'.
    """
    out, source = _pick(rows, period)
    if (_R543_NATURE_BY_CONTENT and opex and opex > 0
            and not (source in (DA_SOURCE_NAME[CASH_FLOW], DA_SOURCE_NAME[EXPENSE_BY_NATURE]) and _is_complete(out))):
        alt = _nature_by_content(rows, period, opex)
        if alt and sum(alt.values()) >= sum(out.values()):      # never lower what the other notes gave
            out, source = alt, DA_SOURCE_NAME[EXPENSE_BY_NATURE]
    return (out, source) if with_source else out


def _is_complete(got: dict) -> bool:
    return bool(got.get(DA_COMBINED) or got.get(DEPRECIATION))


def _unit_contradicted(cash_flow: dict, others: list) -> bool:
    """R454-c: the cash-flow note prints won under a '천원' heading (대양금속 20220422000724 separate table 130: 2,455 trillion against 2.4B in
    the expense-by-nature note of the same filing). 500 times another complete note of the filing is a unit error, not a definition."""
    total = sum(cash_flow.values())
    other = [sum(o.values()) for o in others if _is_complete(o)]
    return bool(other) and total >= 500 * max(other)


def _pick(rows, period: str):
    # interim 은 누적 열을 골라야 한다(모듈 docstring 참조).
    prefer_cum = period != "FY"

    by_topic: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        topic = map_topic(r.section_path)
        if topic in DA_SOURCE_PRIORITY:
            by_topic[topic][r.section_path].append(_Row(r))

    def _from_topic(topic: str, total_column: bool = True, mixed_rou: bool = True) -> dict[str, int]:
        """한 주제에서 당기 D&A 버킷을 뽑는다(표 하나만 채택)."""
        for _section, srows in by_topic.get(topic, {}).items():
            # ★한 주석 안에 형제표가 아닌 표가 여러 개일 수 있다(판관비를 부문별로 쪼갠 표,
            #   법인세 주석의 일시적차이 표 등). 그 표들의 col_index=0 이 전부 rank 0 이므로
            #   그냥 합치면 **같은 비용을 여러 번 더한다**(실측: v2 대비 2.87배).
            #   → table_seq 단위로 모은 뒤 **표 하나만** 채택한다.
            per_table: dict[int, dict[str, int]] = {}
            for cell in resolve_periods(srows, prefer_cumulative=prefer_cum, total_column=total_column):
                if cell.period_rank != 0:          # 당기만
                    continue
                if is_grant_offset(cell.label_raw) or is_da_transfer(cell.label_raw):      # R542, R542-b: non-cash table
                    continue
                bucket = classify_da_label(cell.label_raw, mixed_rou=mixed_rou and topic == CASH_FLOW)  # R454-b
                if bucket is None:
                    continue
                acc = per_table.setdefault(cell.table_seq, {})
                acc[bucket] = acc.get(bucket, 0) + abs(cell.value_won)
            if not per_table:
                continue
            # 신호가 가장 풍부한 표(버킷 종류 수) → 동률이면 앞선 표(작은 table_seq).
            best_seq = max(per_table, key=lambda s: (len(per_table[s]), -s))
            acc = per_table[best_seq]

            out: dict[str, int] = {}
            if acc.get(DA_COMBINED):
                # 결합 표기('감가상각비와 무형자산상각비')는 그 자체가 D&A 합계다.
                # ★단, 결합 행과 **나란히** 별도 행이 오는 서식이 흔하다(실측 7건) →
                #   세부 버킷을 따로 내보내면 rule_additive_da 가 da_direct 를 우선하며
                #   별도 행을 버린다. 여기서 합쳐 넘긴다.
                out[DA_COMBINED] = (acc[DA_COMBINED]
                                    + acc.get(DEPRECIATION, 0)
                                    + acc.get(DEPRECIATION_ROU, 0)
                                    + acc.get(AMORTIZATION, 0))
            else:
                for k in (DEPRECIATION, DEPRECIATION_ROU, AMORTIZATION):
                    if acc.get(k):
                        out[k] = acc[k]
            if out:
                return out
        return {}

    # ① 완결형은 **먼저 성립하는 하나**만 쓴다(여러 개를 합치면 같은 비용을 이중 계상).
    #    ★단, '값이 하나라도 나왔다'로 채택하면 안 된다. 상위 소스가 **불완전한 결과**를
    #      내놓으면 더 나은 하위 소스가 막힌다.
    #      실측 01274329(성일하이텍) FY2024:
    #        비용의성격별 → '당기손익으로 인식된 감가상각비, 무형자산상각비, 손상차손(환입)'
    #          = 20,893,933,000 은 손상차손이 섞여 있어 배제 → 무형자산상각비 423,373,000 만 남음
    #        현금흐름표   → '감가상각비에 대한 조정' 20,965,887,000
    #                      '무형자산상각비에 대한 조정' 423,373,000  ← 깨끗하게 분리됨
    #      감가상각 없이 상각비만 있는 결과는 D&A 로서 불완전하다 → 완전한 소스를 우선한다.
    partial = None
    for topic in _BROAD_ORDER:
        got = _from_topic(topic)
        if not got:
            continue
        # only for a result that R454-b made complete: against an SG&A share or a wrong unit in the OTHER note the ratio alone proves
        # nothing, so the choices made before R454 stay as they are
        if (topic == CASH_FLOW and not _is_complete(_from_topic(topic, mixed_rou=False))
                and _unit_contradicted(got, [_from_topic(t) for t in _BROAD_ORDER[1:]])):
            continue
        # R231: right-of-use depreciation alone is not complete — the main depreciation line
        # may be printed in a form the label classifier missed (애경산업 2025H1 '유형자산상각비')
        complete = _is_complete(got)
        if complete:
            return got, DA_SOURCE_NAME[topic]
        if partial is None:
            partial = (got, DA_SOURCE_NAME[topic])   # 감가상각분이 없는 반쪽 결과 — 마지막 수단으로만

    # ② 완결형이 없으면 구성요소형을 **전부 합산**한다. 자산군별 주석이라 하나만 고르면
    #    나머지가 통째로 빠진다(실측 01274329: 투자부동산 879만만 잡고 리스 14.9억 누락).
    def _components(total_column: bool) -> dict[str, int]:
        merged: dict[str, int] = {}
        for topic in DA_SOURCE_COMPONENT:
            for k, v in _from_topic(topic, total_column).items():
                merged[k] = merged.get(k, 0) + v
        return merged

    merged = _components(True)
    # R454: a value that exists only through the total column needs a PP&E section with a depreciation row behind it ('유형자산', also inside '유형자산 및 투자부동산').
    # KT 2015 consolidated has the investment property note alone: 48.5B is not the D&A of a company that prints trillions.
    if merged and not _components(False) and not any(
            "유형자산" in re.sub(r"\s+", "", sec or "") and any(classify_da_label(r.label_raw) == DEPRECIATION for r in srows)
            for t in DA_SOURCE_COMPONENT for sec, srows in by_topic.get(t, {}).items()):
        merged = {}
    if merged:
        return merged, "component_note"

    # ③ 마지막 수단 — 완결형의 반쪽 결과(감가상각분 없이 상각비만). 구성요소형까지 없을 때만.
    return partial or ({}, None)
