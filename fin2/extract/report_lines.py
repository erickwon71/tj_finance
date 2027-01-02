"""
계층2 추출기 — 보고서 원문을 report_lines tree 로 **판단 없이** 충실전사한다
(4계층 재설계, docs/plans/rearchitecture_4layer_2026-07-19.md §계층2).

fin2/extract/text.py(Track B) 의 추출엔진을 그대로 재사용한다 — 섹션 네비게이터
(`_detect_body_statement_tables`)·단위선언(`declared_unit`)·금액셀 정규식(`_AMOUNT_CELL_RE`,
간접적으로 `table_extractor.extract_rows` 를 통해)·직접행 순회(`table_direct_rows`)까지 전부
동일 경로. **다른 점은 canonical 매핑을 아예 호출하지 않는다는 것**뿐이다:
  - account_mapper.map() 호출 없음 → canonical_account 컬럼 자체가 없음.
  - text.py 의 comp_attr(귀속행 라우팅)·total_comprehensive_income 스킵 트릭은 canonical
    라우팅 전용 로직이라 여기선 불필요(그 라벨들도 label_raw 그대로 각자 행으로 남는다).
  - 값 충돌 시 "둘 다 버리고 보류"(text.py `_add`)도 여기선 없음 — 같은 라벨이 서로 다른
    위치(예 금융업 이중섹션)에 나오면 **둘 다 보존**하는 게 계층2 의 목적이다(계층3 이 합산).

row_order/depth(raw_indent)는 `RowData`(table_extractor.extract_rows)가 이미 계산해 두므로 그대로
옮겨 담는다(신규 로직 아님). section_path(들여쓰기 stack 경로)·node_role(P/S/F)·table_seq/
table_title 은 여기서 산출한다.

★ is_subtotal 컬럼은 두지 않는다 — 2026-07-21 실측 결론. 진짜 소계의 55.3% 가 '자식을 거느린
행'(node_role='P')이고 라벨에 '계'가 없어(유동자산·영업활동현금흐름 …) 텍스트 규칙으로는 잡히지
않는다. 반대로 IS 의 매출총이익·영업이익은 자식이 없는 워터폴 이정표라 이중계산 위험 자체가 없고,
그건 canonical 매핑(=계층3) 문제다. 그래서 계층2 는 node_role(구조 사실)만 남긴다. 근거·수치는
`collector/models.py:ReportLine` docstring 과 `scripts/measure_subtotal_position.py` 참고.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from loguru import logger

import functools
import json
import re
import parser.xml.table_extractor as _te

from parser.xml.dart_xml_parser import _parse_xml_file
from parser.xml.table_extractor import (
    extract_rows, _join_split_leading_digit_by_row_sum, _split_label_amounts, _get_cells, _NUMBER_PATTERN, expand_table_grid,
    RowData, _header_rule_name, _is_fs_title_row, _detect_indent, _first_cell_indent,
    _table_has_comma_note_column, _table_has_note_header,
    parse_header_columns, fold_spanned_header_columns, select_by_header_columns, drop_mismatched_granularity_columns,
    update_dual_closing_runs, resolve_collapsed_period_span, resolve_truncated_period_header,
    HeaderColumn, _repair_dot_grouped_cells, apply_source_typo_fixes,
    unresolved_dot_cell_indices, is_decimal_price_label, _MULTI_DOT_GROUPED_RE,
)

# ★R116(2026-09-14, 사용자 원문대조로 확정) — 형지I&C 20160516001490·드림시큐리티
# 20160511001294: Q1 보고서인데 IS 표 전체가 "3개월" 칸만 채우고 "누적" 칸은 통째로
# 공란이다("당기순이익" 행만 예외적으로 둘 다 채워 두 값이 동일함을 필자 스스로 증명).
# 1분기는 정의상 3개월=누적이라 원문 자체의 기재누락으로 판단되지만, 이 등식이 Q1
# 에서만 성립하고(H1/Q3 는 다름) 실측도 이 두 필링에서만 확인됐으므로 R3/R85 원칙(누적
# 공란 → 3개월로 대체 안 함)을 전사 정책으로 뒤집지 않고 이 예외목록으로만 좁힌다.
# 상세 근거는 `parser/xml/table_extractor.py::select_by_header_columns` R116 docstring.
_Q1_CUM_BLANK_USE_3M_RCEPTS = frozenset({
    "20160516001490",  # 형지I&C 2016 Q1
    "20160511001294",  # 드림시큐리티 2016 Q1
    "20170512001930",  # 조광페인트 2017 Q1(2026-09-14 후속 실측, 동일 패턴)
    "20190527000008",  # 자이글 2019 Q1(2026-09-14 후속 실측, 동일 패턴)
    "20180515002398",  # 평화산업 2018 Q1(2026-09-15 후속 실측, IS_separate 이상치
                        # 재검증 중 발견 — 별도 손익계산서만 3개월 채우고 누적은
                        # 공란, 당기순이익 행만 예외로 둘 다 채워 등식 확인)
    "20210517001891",  # APS 2021 Q1(2026-09-16 후속 실측, 최종 전체 재적재 후
                        # IS_separate 이상치 재검증 중 발견 — 형지I&C/평화산업과
                        # 완전히 같은 패턴: 당기순이익 행만 3개월=누적 두 값 다 채워
                        # 등식을 필자 스스로 증명, 나머지 전 행은 누적 공란)
    "20150514004898",  # 형지I&C 2015 Q1(2026-09-16 후속 실측 — 위 20160516001490과
                        # 다른 rcept·다른 연도, 같은 회사가 다른 분기에도 같은 패턴을
                        # 반복. 6열 헤더(당기 3개월/누적, 전기 3개월/누적, 전전기 FY,
                        # 전전전기 FY) — 당기·전기 둘 다 "누적" 열이 공란)
    # 2026-10-23 (batch 233) — 위 20150514004898 의 정정 제출본 2건. 같은 문서라 표 내용이
    # 같다(별도 IS 당기 3개월 39,865,625·연결 (217,995,797) 등 동일, 누적 열 전부 공란).
    "20150515000009",  # 형지I&C 2015 Q1 정정본(웹뷰 인쇄본 출처)
    "20150519000237",  # 형지I&C 2015 Q1 정정본(웹뷰 인쇄본 출처)
    # 2026-10-27 — 강원랜드 2016·2017 Q1: IS 연결·별도 표가 3개월 열만 채우고 누적 열은 당기순이익
    # 행까지 전부 공란(자기증명 없음). 반기보고서의 `반기 누적 − 2분기 3개월` 이 이 1분기 3개월 값과
    # 정확히 일치함을 확인했다(20160816000077·20170811000749, 연결·별도 매출·매출원가, 2017 은 순이익도).
    "20160516001323",  # 강원랜드 2016 Q1(IS 연결·별도)
    "20170515004574",  # 강원랜드 2017 Q1(IS 별도)
    # 2026-10-27 — same pattern, same proof (H1 report: H1 cumulative - Q2 3-month == this Q1 3-month):
    # 오늘이엔엠 20150813000836 (IS 연결: cost of sales, gross profit, operating income, net income),
    # 우양에이치씨 20160816002117 (IS 별도: sales, cost of sales, gross profit, operating income, net income).
    "20150515001311",  # 오늘이엔엠 2015 Q1(IS 연결)
    "20160516001736",  # 우양에이치씨 2016 Q1(IS 별도)
})

# 2026-10-27 - Q1 filings whose cumulative column PRINTS `0` (not blank) next to a non-zero 3-month value.
# Q1 cumulative equals the 3-month figure by definition, so the 0 is an unfilled placeholder. Each entry
# needs the H1 proof (H1 cumulative - Q2 3-month == this Q1 3-month) and must also be in the list above
# (the blank-cumulative fill is the switch that lets the 3-month value stand in).
_Q1_CUM_PRINTED_ZERO_USE_3M_RCEPTS = frozenset({
    "20170515004574",  # 강원랜드 2017 Q1(IS 연결: 매출 422,970,649,918 = 809,961,741,942 - 386,991,092,024)
})


# R160 (2026-10-12, user decision): markers for unreadable printed cells in the column choice.
# Far beyond any amount (parse_amount caps at _AMOUNT_SANE_MAX), one per cell position.
_UNREADABLE_MARK_BASE = -(10 ** 30)


# R125/R377: first fiscal year whose [detail, subtotal] two-cell period groups are read per row.
_DUPLICATE_SUBTYPE_MIN_FY = 2014


def _unreadable_markers(row) -> tuple[list, dict]:
    """(amounts with each unresolved '.'-broken cell replaced by a unique marker, {marker: text}).
    The row's own amounts are untouched; no markers -> (row.amounts, {})."""
    idx = [i for i in unresolved_dot_cell_indices(row.raw_amounts, row.account_name)
           if i < len(row.amounts) and row.amounts[i] is None]
    if not idx:
        return row.amounts, {}
    amounts, marks = list(row.amounts), {}
    for i in idx:
        amounts[i] = _UNREADABLE_MARK_BASE - i
        marks[amounts[i]] = (row.raw_amounts[i] or "").strip()[:64]
    return amounts, marks


def _q1_cum_fill_on(report_fiscal_period, rcept_no: str, q1_cum_blank_use_3m: bool) -> bool:
    """R116/R154 — may a blank Q1 cumulative cell take the 3-month value?

    Since 2026-10-11 (user decision, PARSING_RULES R116/R154) this is a **blank fill** under R0-2:
    layer 2 keeps the blank (the row is not stored), and the filled row reaches layer 3 as a
    `layer3_cell_corrections` 'fill' (as_printed step `R154_q1_cum_fill`). The body path and the
    EPS path both ask this one function (R153: the two paths must get the same flag).
    """
    return (repair_on("R154_q1_cum_fill")
            and report_fiscal_period == "Q1"
            and (rcept_no in _Q1_CUM_BLANK_USE_3M_RCEPTS or q1_cum_blank_use_3m))

# ★R120(2026-09-14, 사용자 확정 — "예외목록으로만 좁힐") — 웹케시 20180814001946,
# 우리기술투자 20200813000621: H1 보고서 IS 표가 같은 라벨을 구분 텍스트 없이 물리적
# 으로 다른 2열에 반복하는데 두 열 다 실제 값이고 서로 다르다(3개월≠누적). DART
# 관행상 무표지 2열은 [3개월,누적] 순서 — Q1 당기순이익 + 이 표 1번째 열 = 이 표
# 2번째 열임을 산수로 직접 검증(사용자 확인). 일반 규칙화 대신 예외목록으로만 좁힌다
# (R6 정책 유지). 상세 근거는 `table_extractor.py::select_by_header_columns` R120.
_HEADERLESS_MERGE_LAST_IS_CUMULATIVE_RCEPTS = frozenset({
    "20180814001946",  # 웹케시 2018 H1
    "20200813000621",  # 우리기술투자 2020 H1
    "20150817000794",  # 삼성생명 2015 H1(2026-09-15 후속 실측, IS_consolidated 이상치
                        # 재검증 중 발견 — 연결 포괄손익계산서가 "제N(당)반기"/
                        # "제N(전)반기" 무표지 COLSPAN=2 병합군 2개 + 단일 FY열 2개인
                        # 6열 헤더. 당반기 병합군 뒷열(14,198,956)이 다른 요약재무정보
                        # 표의 같은 기간 값과 정확히 일치함을 대조 확인)
    # ★2026-09-16(같은 날 후속, 5번 임계값 재검토 스캔 — 사용자 지시 "지금 원인
    # 조사+수정") 3건 추가 — 전부 "요약재무정보" 서식(공식 재무제표 섹션이 빈
    # placeholder)의 IS 표가 "3개월"/"누적" 서브헤더 행을 아예 누락한 채 COLSPAN=2
    # 무표지 병합군만 남긴 경우. R120과 동일 메커니즘(같은 문서 안 다른 basis의
    # 같은 표가 서브헤더를 정상 보유 — 물리열 순서가 항상 [3개월,누적]임을 재확인),
    # 서로 다른 실측 근거로 개별 확정:
    "20191129000890",  # 바이오플러스 2019 Q3(IS_consolidated) — 별도 표는 "3개월"/
                        # "누적" 서브헤더 정상 보유, 연결 표만 서브헤더 행 자체가
                        # 없음(원문 결함). 매출액 등 물리열 값이 별도 표와 동일 값
                        # (12,050,665,141)을 가진 열이 뒤쪽(position1) — DART
                        # 관행([3개월,누적]) 그대로.
    "20201116001931",  # 우리기술투자 2020 Q3(IS_consolidated) — header_cols 는
                        # 성공하나(THEAD 아닌 TBODY 헤더행이라 R88 grid가 subtype
                        # 텍스트 "3개월"/"누 적"를 못 읽음) subtype=None 상태로
                        # 판정불가 분기에 진입. 별도 표는 정상 처리되던 것과 비교해
                        # 값 크기(영업수익 3개월 16,495,257,853 < 누적
                        # 18,344,549,484)가 [3개월,누적] 순서와 일치함을 확인.
    "20210210000442",  # 메이슨캐피탈 2021 Q3(IS_separate) — 위 2건과 반대로
                        # **별도** 표만 서브헤더가 없고 연결 표는 정상 보유(같은
                        # 문서 안에서 basis에 따라 어느 쪽이 결함인지 다를 수 있음을
                        # 보여주는 사례). 영업수익 3개월 1,201,859,418 < 누적
                        # 4,499,489,903 로 [3개월,누적] 순서 일치 확인.
    # ★2026-10-23 batch 213 defer 71건 — 위와 같은 서브헤더 누락 IS 표 4건. 각 필링을 직전
    # 보고서의 누적값으로 산수 검증했다(당기 3개월 + 직전 누적 = 이 표 2번째 열):
    "20170214000618",  # 메이슨캐피탈 2017 Q3(IS 별도·연결) — 별도 -1,455,696,866 + H1(20161114001395)
                        # -1,963,119,258 = -3,418,816,124, 연결 -2,098,764,814 + H1 -1,681,213,760 = -3,779,978,574
    "20191114001024",  # 메이슨캐피탈 2020 H1(IS 별도) — -1,586,076,497 + Q1(20190814001104) 891,175,739 = -694,900,758
    "20201116000320",  # 메이슨캐피탈 2021 H1(IS 별도) — 1,731,906,497 + Q1(20200814001123) -568,240,211 = 1,163,666,286
    "20161114000977",  # SBI인베스트먼트 2016 Q3(IS 연결) — 312,095,989 + H1(20160816000951) 863,923,791 = 1,176,019,780
})

# ★R118(2026-09-14, 사용자 원문대조로 확정 — "별도는 정상인데 연결이 원문 오타") —
# 제주은행 20160516002967 CF 연결 표 헤더가 "제57기 1분기"를 물리적으로 다른 두 열에
# **완전히 동일한 텍스트**로 중복 기재했다(구분 텍스트 전혀 없어 일반 규칙으로 판별
# 불가). 회계항등식(기초=전기말) 역산으로 확인: 두 번째 열(position1)은 실제로는
# "제56기 1분기"(전기, 2015 Q1)인데 원문 필자가 라벨을 잘못 복사했다 — 첫 열의
# 기초현금이 3번째 열("제56기" 연간표)의 기말현금과 일치하고, 두 번째 열의 기초/기말
# 현금은 "제56기"/"제55기" 연간표의 기초·기말과 정확히 이어진다(사용자 확인).
# 텍스트만으로는 절대 구분 불가능해 일반 규칙으로 확장하지 않고, 이 rcept 의 이
# statement×basis 조합 하나에만 한정한 예외 교정으로 처리한다.
_R118_DUPLICATE_PERIOD_LABEL_FIX: dict[tuple[str, str, str], dict[int, int]] = {
    # (rcept_no, statement, basis) -> {position(라벨열 제외 0-based): 교정된 period_rank}
    ("20160516002967", "CF", "consolidated"): {1: 1},  # 제주은행 2016 Q1
    # SBI인베스트먼트 20161114000977 연결 IS (batch 213): second 3개월/누적 group is headed "제 31 기 3분기"
    # again (separate table: "제 30 기 3분기"), the FY columns follow. Cum 1,176,019,780 = 312,095,989 +
    # H1 863,923,791 (20160816000951), so the first group is the current period.
    ("20161114000977", "IS", "consolidated"): {3: 1, 4: 1, 5: 2, 6: 3},
    # 제주은행 2022FY CF 연결(사용자 확인, "제주은행 보고서 단순 오타야") — 헤더가
    # "제62기"(당기,정상) / "제62기"(전기, 원문에 제61기라고 썼어야 함) / "제61기"
    # (전전기, 원문에 제60기라고 썼어야 함) 순으로 전부 한 기수씩 밀려 중복·오기재
    # 됐다. 회계항등식(기초=전기말) 역산 확인: position2/3(2번째 "제62기" 그룹)의
    # 기초현금(302,547)이 position4/5(3번째 그룹, "제61기")의 기말현금과 정확히
    # 일치 → 2번째 그룹은 전기(rank1), 3번째 그룹은 전전기(rank2)로 교정.
    ("20230314001271", "CF", "consolidated"): {2: 1, 3: 1, 4: 2, 5: 2},
    # 이노시뮬레이션 2019FY IS 별도(사용자 확인, "단순 오타로 보여") — 헤더가
    # "제19기(2018.01.01~2018.12.31)"를 완전히 동일하게 2번 반복하는데, 같은 필링의
    # BS 별도는 정상(제20기/제19기/제18기, 중복 없음) — IS 만 position0 이 "제20기"
    # 라고 썼어야 할 걸 "제19기"로 잘못 복사했다. position1(원 rank0)→전기(rank1),
    # position2(원 rank1)→전전기(rank2)로 한 칸씩 밀어 교정.
    ("20200330004128", "IS", "separate"): {1: 1, 2: 2},
    # DSC인베스트먼트 2023 Q1 IS 별도(4개 이상치 카테고리 재검증 중 발견, 2026-09-15) —
    # 헤더가 "제11(당)기 1분기"를 COLSPAN=2(3개월/누적) 그룹째로 완전히 동일하게 2번
    # 반복한다. 실측 값 대조로 확정: 두 그룹의 값이 서로 다르다(예: 영업수익
    # 6,806,498,698 vs 8,016,968,098) — 원문이 두 번째 그룹 제목을 "제10(전)기
    # 1분기"라고 썼어야 할 걸 복붙 실수로 "제11(당)기 1분기"라고 잘못 적었다.
    # position2/3(2번째 그룹, 3개월/누적)을 전기(rank1)로 교정.
    ("20230515002273", "IS", "separate"): {2: 1, 3: 1},
    # 이랜시스 2018FY CF 별도(4개 이상치 카테고리 재검증 중 발견, 2026-09-15) — 헤더가
    # "제1(당)기"를 완전히 동일하게 2번 반복(설립 첫해 신설법인). 회계항등식으로 확정:
    # 2번째 열의 기말현금(322,115,040)이 1번째 열의 기초현금과 정확히 일치 → 2번째
    # 열은 실제로 전기(설립일~2017.12.31, rank1)인데 원문이 "제1(당)기"라고 잘못
    # 복사했다. position2(주석열 제외 2번째 실데이터열)를 전기(rank1)로 교정.
    ("20190401000391", "CF", "separate"): {2: 1},
    # 신영증권 2022FY CF 별도(CF_separate 이상치 재검증 중 발견, 2026-09-15) — 헤더가
    # "제68기"(당기, 정상)/"제67기"(전기)/"제66기"(전전기) 순이어야 할 걸 "제67기"를
    # 2번 반복해 첫 그룹(당기)까지 전기와 같은 텍스트로 오기재했다. 원래는 rank0(4개
    # 물리열 병합)·rank1(2개 물리열)로 잘못 묶여, rank0 안에서 "실값 2개"(당기+전기가
    # 뒤섞임)로 R6 판정불가 → col0 대부분 유실. position0/1은 그대로 rank0(당기),
    # position2/3(2번째 "제67기" 그룹=진짜 전기)을 rank1로, position4/5("제66기"=
    # 전전기)를 rank2로 분리 교정.
    ("20220615000399", "CF", "separate"): {2: 1, 3: 1, 4: 2, 5: 2},
    # 제주은행 2020FY BS 별도(은행계정 본표; missing_row #126623, 2026-10-20) — 헤더가
    # "제60기"(당기여야 할 제61기)/"제60기"/"제59기" 순으로 첫 그룹만 한 기수 낮게 오기재.
    # COLSPAN=2 3그룹(금액+빈 칸)이라 position0/1·2/3 이 같은 라벨로 rank0 에 합쳐져 제60기
    # 값(338,948)과 제59기 값(338,485)이 당기 열로 섞이고 표가 중복 검출돼 본표가 안 실렸다.
    # 같은 필링 요약재무정보 BS(제61기/제60기/제59기)의 현금 및 예치금 302,541 / 338,948 /
    # 338,485 와 열 순서·값이 일치 → 1번째 그룹=당기(rank0), 2번째=전기(rank1), 3번째=전전기(rank2).
    ("20210316000922", "BS", "separate"): {2: 1, 3: 1, 4: 2, 5: 2},
}

# R118 — optional guard for entries whose (rcept, statement, basis) holds several tables with
# different column counts: the fix applies only to the table with exactly this many data
# columns. 제주은행 20210316000922 BS 별도 has the 6-column 은행계정 table (typo header) and a
# 3-column 신탁계정 table; without the guard the fix overwrote the trust table's position 2
# (2018 column) and dropped its prior-period values. Older entries have no guard (unchanged).
_R118_REQUIRED_NCOLS: dict[tuple[str, str, str], int] = {
    ("20210316000922", "BS", "separate"): 6,
}


def _apply_duplicate_period_label_fix(header_cols, rcept_no, statement, basis):
    """R118 — 위 예외목록에 있는 (rcept, statement, basis)에서만 특정 position 의
    period_rank 를 교정한다. 목록에 없으면 무변경(회귀 없음)."""
    fix = _R118_DUPLICATE_PERIOD_LABEL_FIX.get((rcept_no, statement, basis))
    if not fix or header_cols is None:
        return header_cols
    need = _R118_REQUIRED_NCOLS.get((rcept_no, statement, basis))
    if need is not None and len(header_cols) != need:
        return header_cols
    return [
        hc if hc.position not in fix else HeaderColumn(
            position=hc.position, period_key=hc.period_key,
            period_rank=fix[hc.position], subtype=hc.subtype, is_note=hc.is_note,
        )
        for hc in header_cols
    ]


from fin2.extract import legacy_notes as _legacy_notes
from parser.common.amount_normalizer import (
    detect_unit_declaration, parse_amount, parse_amount_decimal, fractional_or_none,
    normalize_account_name, strip_cell_whitespace, is_malformed_comma_amount_cell, _CELL_OWN_WON_RE)
from parser.common.amount_normalizer import is_split_grouped_amount   # R442
from parser.common.amount_normalizer import is_space_grouped_amount   # R524
from parser.common.amount_normalizer import r278b_scope as _r278b_scope   # R278-b (FY2014+ two-piece space thousands)

from parser.xml.section_detector import (
    assign_tables_to_dart_sections, assign_note_tables_with_titles,
    SEC_CONSOL_NOTE, SEC_SEP_NOTE, table_direct_rows,
)
from fin2.extract.other_entity_tables import drop_other_entity_tables
from fin2.extract import note_scope as _note_scope
from fin2.extract.note_scope import note_line_excluded, prior_row_block_keys, scope_extracted_lines
from fin2.extract.text import (
    _SECTION_META, _detect_fin_type, _detect_body_statement_tables,
    _interim_cumulative_cols, _adecimal_from_unit, _synth_acontext,
    declared_unit, declaration_text, inherited_declaration_text, _table_has_data_rows,
    document_default_unit, nearest_section_default_unit,
)
from fin2.extract.units import ColumnUnits, FX_ONLY, SRC_FX
from fin2.extract.fx_amounts import NoteFxRow, ReportLineList, extract_fx_cell
from fin2.extract import units as _units
from fin2.extract.legacy_pre2015 import (
    detect_pre2015_body_statement_tables, detect_squished_bs_total_assets,
)
from fin2.extract.report_lines_inline_xbrl_overlay import (
    overlay_dividends_paid_sign,
    overlay_tax_expense_value,
)
from fin2.extract.sce_sign_repair import (
    apply_dated_balance_signs, apply_manual_sign_fixes, repair_sce_balance_tolerance,
    repair_sce_row_identity, repair_sce_sibling_cells, repair_sce_sign_loss,
    rerun_sign_loss_after_row_identity,
)
from fin2.extract.cf_cash_sign_repair import repair_cf_cash_sign_loss
from fin2.extract.cf_outflow_sign import repair_cf_outflow_section_signs
from fin2.extract.sce_as_printed import apply_as_printed_cells
from fin2.extract.sce_source_defects import apply_source_defect_fixes, verify_row_drops
from fin2.extract.as_printed import checkpoint, repair_on

# report_fiscal_year 가 이 값 이하면 pre-2015 K-GAAP 라우팅을 먼저 시도한다(설계문서
# `docs/plans/pre2015_layer2_backfill_phase2_design_2026-08-10.md` §2-1·§3-3 잔여항목③
# "2009~2010 전환기 라우팅 순서"의 구현 결정). 2011+ 는 손대지 않는다 — Phase2 실측
# (`pre2015_boundary_walk_prototype_probe_2026-08-10.md`)이 **2011~2014 는 기존 2015+
# 주경로가 이미 100% 성공**(TITLE 소멸로 우연히 형제 back-scan 이 맞아떨어짐)한다고 확정했고,
# 새 경로는 1999~2010 표본에서만 검증됐다(회귀 방지 원칙, 설계문서 §4).
_PRE2015_ROUTING_MAX_FY = 2010

# ★R121(2026-09-14, 사용자 확인 — "더블유게임즈 해당 기간 3,4기는 연결대상이 아니야")
# 더블유게임즈 20160520000534(2015FY): 문서의 "2. 연결재무제표" 섹션에 물리적으로 표가
# 있어(유진로봇류 "완전공백 섹션"과 다름) 정상 추출 경로를 그대로 타지만, 그 표들이
# 담은 값은 이 필링 자신의 당기(제4기)·전기(제3기) 것이 아니라 **제2기(2013) 시점의
# 옛 자본변동표/EPS 수치**뿐이다(SCE 전 col_index 가 "2013.01.01"/"2013.12.31" 날짜
# 라벨, IS 는 EPS 2줄만) — 지주사 전환 이전 시절 데이터가 남아있는 것으로, 사용자가
# 원문 확인 후 "3,4기는 연결대상 아니다"로 확정. 이런 표는 "빈 섹션"이 아니라서
# `_detect_body_statement_tables`가 정상적으로 찾아버리고, 값 자체도 억지로 재계산할
# 근거가 없어(제2기 수치를 당기/전기로 재배정할 방법이 없음) 아예 배제한다.
# 연결(_C) 섹션 코드를 통째로 스킵 — 별도(_S)는 무영향.
_MANUAL_NO_CONSOLIDATED_FS_RCEPTS = frozenset({
    "20160520000534",  # 더블유게임즈 2015FY [기재정정]사업보고서 — 제3·4기 연결비대상(사용자 확인)
    # 위와 같은 회사·같은 기간의 원본(정정 전, is_final=False) — 4개 이상치 카테고리
    # 재검증 중 발견(원본도 report_lines 에 적재돼 IS_consolidated=2건으로 걸림).
    # 같은 이슈(제4기 당기 연결 열이 원문 자체에서 전부 공란)라 동일 처리.
    "20160329000657",  # 더블유게임즈 2015FY 사업보고서(원본)
})

# ★R132(2026-09-16, 사용자 확인 — "이 rcept만 단위 오버라이드 예외 추가") 넷마블
# 20180402005173(2017FY): 연결·별도 IS·CF 표 전부 "(단위: 백만원)"이라고 선언돼 있는데,
# 실제 셀 값은 이미 원(WON) 단위 그대로다(자기모순 단위선언 — 원문 자체의 오기재,
# 표시통화·소수점 문제 아님). 예: 연결 영업수익 "2,424,755,040,569"는 그대로 2.42조원
# (넷마블 2017 실제 공시 매출과 일치) — 만약 정말 백만원 단위였다면 2.42×10¹⁸원이라는
# 불가능한 값이 된다. `_AMOUNT_SANE_MAX`(1경원 상한, R3)가 ×1,000,000 을 적용한 결과를
# 정상적으로 거부해 매출액/영업이익/당기순이익 등 핵심 행 대부분이 통째로 결측 처리됐다
# (실측: IS_separate 19행 중 12행, CF_separate 유사 붕괴). 이 자기모순은 문서 전체(BS
# 포함 4개 표×연결/별도)에 걸쳐 있어 표별이 아니라 rcept 단위로 배수를 1(원)로 강제한다.
# 일반화하지 않는 이유 — 이런 "선언 배수가 실제 자릿수와 안 맞음"은 단위 declaration
# 파싱 성공/실패와 무관한 **필자의 오기재**라 다른 필링에 이 정도로 큰(10⁶배) 자기모순이
# 항상 존재한다고 가정할 근거가 없다(원문대조로 확인된 필링에만 좁힌다, R6 유지).
_MANUAL_UNIT_OVERRIDE_MULTIPLIER_RCEPTS: dict[str, int] = {
    "20180402005173": 1,  # 넷마블 2017FY — "(단위: 백만원)" 선언이 자기모순, 실제는 원(WON)
    # ★2026-09-16(같은 날 후속, BS 전수스캔 — 사용자 지시 "1,3,5번 이어서") 4건 추가.
    # 넷마블과 동일 유형(재무상태표가 "(단위 : 백만원)"이라고 선언했는데 실제 셀 값이
    # 이미 원(WON) 단위) — 각각 문서 내 다른 단위(천원/백만원)로 같은 계정을 중복 공시한
    # 별도 표(부채비율 주석, 배당 관련 요약재무정보 등)와 원문 대조해 확정.
    "20191114000246": 1,  # 아즈텍WB 2019Q3 — 자산총계 원문 114,055,541,787(부채비율
                          # 주석의 "천원" 표시 20,117,419천원=20,117,419,000원과 일치)
    "20210817001851": 1,  # HL D&I 2021H1 — 장기매출채권 원문 5,178,755,690(부채비율
                          # 주석의 "백만원" 표시 5,179백만원과 일치)
    "20170814002311": 1,  # 동성케미컬 2017H1 — 유동자산 원문 363,304,597,206(반기 시점
                          # 회사 규모상 3,633억원이 타당, 백만원 그대로면 363경원 불가능값)
    "20241114002786": 1,  # 소노스퀘어 2024Q3 — 유동자산 원문 61,190,747,942(소형사
                          # 규모상 612억원이 타당, 백만원 그대로면 61경원 불가능값)
    # ★2026-09-16(같은 날 후속, BS 임계값 +3 확장 재검토 — 사용자 지시 "상폐21개사
    # 삭제하고 이어서 +3씩 올려서 확인") 1건 추가.
    "20230323001157": 1,  # 소프트센 2022FY — 재고자산 원문 그대로 4,334,282,109(43억원
                          # 규모가 소형사 재고자산으로 타당, 백만원 그대로면 4.3경원
                          # 불가능값). 자산총계/부채총계/자본총계 등 총계행이 전부
                          # _AMOUNT_SANE_MAX 초과로 결측된 채(BS_consolidated 22행,
                          # 세부항목만 잔존) 임계값 확장 스캔에 걸려 발견.
}

# R169 — the same defect, confirmed per (rcept, section) by
# `scripts/unit_self_contradiction_scan.py` instead of by hand: the section's raw amounts
# read at multiplier k match the same company's other filings exactly (prior-period
# comparatives), and no other k does. The data file is generated by that scan (--apply);
# a section absent from it keeps its declared unit (R6).
_PROVED_UNIT_OVERRIDES_PATH = (
    Path(__file__).resolve().parent / "data" / "unit_self_contradiction_overrides.json"
)


def _load_proved_unit_overrides() -> dict[str, dict[str, int]]:
    # Fail loudly if the file is missing — a silent empty dict would make reloads
    # quietly re-store the wrong unit.
    with open(_PROVED_UNIT_OVERRIDES_PATH, encoding="utf-8") as f:
        return {rc: {code: int(m) for code, m in secs.items()} for rc, secs in json.load(f).items()}


_PROVED_UNIT_OVERRIDES: dict[str, dict[str, int]] = _load_proved_unit_overrides()


def _unit_override(rcept_no: str, section_code: str) -> tuple[int, str, str] | None:
    """(multiplier, unit_source, decl_raw) when the declared unit is known to be wrong."""
    if rcept_no in _MANUAL_UNIT_OVERRIDE_MULTIPLIER_RCEPTS:
        # unit_source 컬럼은 String(14) — "manual_unit"(11자)로 짧게 표기.
        return (_MANUAL_UNIT_OVERRIDE_MULTIPLIER_RCEPTS[rcept_no], "manual_unit",
                "R132 자기모순 단위선언 수기교정")
    m = _PROVED_UNIT_OVERRIDES.get(rcept_no, {}).get(section_code)
    if m is not None:
        return m, "proved_unit", "R169/R238 자기모순 단위선언 — 타 필링 동일값 대조로 확정"
    return None

def _merge_missing_codes(primary: dict, fallback_fn) -> dict:
    """`primary` 가 못 채운 섹션코드만 `fallback_fn()` 결과로 보충. 덮어쓰지 않는다.

    본문 탐지기 전용이 아니다 — 딕셔너리 {섹션코드: [(표, 단위, ...)]} in/out 계약만
    지키면 어떤 탐지기 쌍이든 재사용 가능(설계문서 `docs/plans/era_routing_fallback_
    and_fiscal_year_correction_parsing_design_2026-09-12.md` §2 — 언젠가 주석에도
    시대별 탐지기가 생기면 같은 헬퍼를 그대로 얹을 수 있다). 호출측이 "언제
    fallback_fn 을 부를지"(항상/primary 가 비었을 때만)를 정한다 — 이 헬퍼 자체는
    "채우는 방법"만 담당(단일 책임).
    """
    groups = dict(primary)
    for code, tables in fallback_fn().items():
        groups.setdefault(code, tables)
    return groups


# ★2026-08-10(Phase3 구현, canary 실측으로 발견) — 문서 전체 단위 "신규경로 빈 결과 시에만
# 폴백"은 전환기(2009~2010)에서 손해다: 신규경로가 IS/CF 는 잡지만 BS 는 못 잡는 문서에서
# "그룹이 비지 않았다"는 이유로 기존 2015+ 경로가 그 문서에서 BS 를 잡을 기회(설계문서 §1-1
# 실측: 2010년 BS 30%·IS/CF 90%, 둘 다 부분적으로 맞는 구간)를 통째로 버린다. 대신 **섹션
# 코드(BS_C/IS_S 등) 단위로 병합**한다 — 신규경로가 채운 키는 그대로 두고, 신규경로가 못 채운
# 키만 기존경로 결과로 보충한다. 같은 표가 두 경로에서 서로 다른 키로 갈릴 위험은 있으나(실측
# 안 됨, 극히 드묾) 완전 누락보다 낫고, 같은 키에 두 번 담기는 중복은 애초에 발생하지 않는다
# (덮어쓰지 않고 setdefault 로만 채움).
def _detect_pre2015_body_statement_tables_merged(root, fin_type: str) -> dict[str, list[tuple]]:
    return _merge_missing_codes(
        detect_pre2015_body_statement_tables(root, fin_type, include_sce=True),
        lambda: _detect_body_statement_tables(root, fin_type, include_sce=True))

# 로컬 선언이 전혀 없을 때 문서 전체 기본 단위를 썼다는 provenance(2026-08-05).
# `fin2/extract/text.py::document_default_unit` 참고.
# ★ report_lines.unit_source 는 varchar(14) — "document_default"(16자)는 INSERT 를 터뜨린다.
SRC_DOC_DEFAULT = "doc_default"
# R67(2026-09-03) — 로컬 선언은 없지만 같은 SECTION-2(재무제표/연결재무제표) 안의 다른
# 표에서 단위를 찾은 경우. `fin2/extract/text.py::nearest_section_default_unit` 참고.
# "section_default"(15자)는 varchar(14)를 터뜨리므로 축약.
SRC_SECTION_DEFAULT = "section_def"
# (A-3, 2026-09-05) 통짜-셀 레거시 BS 표에서 `detect_squished_bs_total_assets()`가
# 복구한 total_assets 단일값 provenance. 단위 자체가 declared/section_def/doc_default
# 어느 경로로 잡혔는지와 무관하게(§design doc §3-4) **이 값이 통짜-셀 복구 경로 산물임을
# 우선 기록** — PDF복구(unit_source='pdf', 항목1)와 같은 관례. 정확히 14자.
SRC_SQUISHED_TOTAL = "squished_total"


def _pick_fallback_unit(table, section_unit_cache: dict, doc_default_unit: tuple):
    """R67(2026-09-03) — 로컬 선언도 FX 도 아닐 때, 같은 SECTION-2 폴백
    (`nearest_section_default_unit`)과 문서 전체 폴백(`doc_default_unit`) 중 **배수가
    더 작은 쪽**을 고른다.

    ★왜 "같은 섹션이 항상 우선"이 아니라 "더 작은 배수"인가(00171867 2006Q3 실측 반례로
    발견) — 같은 "4. 재무제표" SECTION-2 **안에서도** 인쇄 관행이 섞일 수 있다: 이 필링은
    본문 대차대조표/손익계산서가 "(단위 :천원)"으로 정상 선언돼 있는데, 그 뒤쪽 같은 섹션에
    로컬선언이 공란인 별도 "3개월/누적" 상세표가 있고, 이 상세표는 이미 **압축 없는 원 단위
    숫자**("18,805,337,508")를 그대로 인쇄해놨다. 단순히 "같은 섹션 첫 선언"만 썼다면 이
    상세표에 ×1000(천원)이 잘못 적용돼 18.8억이 아니라 18.8조가 됐을 것 — 인접 분기값들
    (7~38억원대, 전부 `declared`)과 3~4자리수 어긋나는 명백한 회귀. 반면 `doc_default_unit`
    (이 필링은 "요약재무정보"에 선언이 없어 회계정책 주석의 "…원(KRW)…" 문구로 unit=1)이
    이미 정답을 갖고 있었다.

    실측 전수(dry-run, 976개 필링·48,500건 교정) 결과 **97.98%가 "더 작은 배수가 정답"**
    방향(과다배수 오적용이 압도적 다수 실패모드)이라, 두 후보 중 작은 쪽을 taking 하는
    것이 가장 보수적이고 안전한 선택이다 — section_def 가 doc_default 보다 사실상 항상
    "더 국지적이라 더 신뢰할 만하다"는 가정을 버리고, 대신 "덜 부풀리는 쪽"을 신뢰한다.
    두 후보 배수가 같으면 section_def 를 우선(더 국지적인 게 여전히 근거로는 낫다).
    반환: (unit, decl_raw, unit_source) — 후보가 하나도 없으면 (None, None, None).
    """
    section_unit, section_decl = nearest_section_default_unit(table, section_unit_cache)
    candidates = [(u, d, src) for u, d, src in (
        (section_unit, section_decl, SRC_SECTION_DEFAULT),
        (doc_default_unit[0], doc_default_unit[1], SRC_DOC_DEFAULT),
    ) if u is not None]
    if not candidates:
        return None, None, None
    return min(candidates, key=lambda c: c[0])

# 주석 표 한 행에서 캡처할 최대 컬럼 수(위치 기준). 주석 표는 컬럼 의미가 제각각(5개년·
# 만기구간·공정가치수준 등)이라 넉넉히 잡아 위치 그대로 전사한다. 값 판단 아님.
#
# ★2026-07-30: 8 → 200. 전수 정방향 조사에서 `extract_rows(num_cols=N)` 의
#   `range(num_cols)` 가 N 번째 이후를 **조용히 버리는 것**이 확인됐다 — 주석
#   3,592,401 셀(주석 원문의 1.62%). 잘리던 것이 유형자산 증감표(토지·건물·기계장치…)
#   처럼 **D&A 산출의 1차 소스**였다. 실측 열 수 분포: 상한 8 은 표의 98.235% 만 덮고
#   최대 열 수는 169 다(`scripts/qa_column_width_dist.py`).
#   상한을 올려도 **빈 열은 행을 만들지 않는다**(None 은 방출 안 함) — 늘어나는 저장량은
#   회수되는 실데이터 그 자체다. 그래서 '넉넉한 안전 한계'로 두고 실제 폭은 표가 정한다.
_NOTE_MAX_COLS = 200

# 자본변동표 금액 열 최대 수. 열은 기간이 아니라 자본 구성요소라 위치 그대로 전사한다.
# ★2026-07-30: 12 → 200(같은 이유). 실측 최대 15 열이고 12 는 98.759% 만 덮었다 —
#   잘리던 col 12~14 에 자본총계가 있었다(20240927000935 '2021.01.01 (기초자본)').
_SCE_MAX_COLS = 200

# 표 헤더의 '제 N 기 (당)/(전)/(전전)' 기간 표기. 기간 수 판정용.
_PERIOD_HDR_RE = re.compile(r"제\s*\d+\s*[（(]?\s*[당전]")


def _detect_period_layout(table) -> tuple[int, bool]:
    """(n_periods, is_multicol) — 표의 기간 수와 '기간당 다열(명세/소계 등)' 여부.

    ★ 보험/증권 재무제표는 한 기간을 2열([당기명세, 당기소계, 전기명세, 전기소계, …])로 인쇄한다.
    그러면 각 데이터행은 기간마다 셀 하나만 채워, num_cols=3 으로는 전전기 이후가 잘린다(삼성생명
    2016 CF 전전기 결측이 이 원인). 헤더의 '제 N 기(당/전)' 수 = n_periods, 데이터행 최대 금액셀
    수 = raw. **raw ≥ 2×n_periods 면 multicol** 로 보고, 호출측이 비어있지 않은 금액을 압축해
    기간값(당기/전기/전전기)으로 매핑한다. (raw ≤ n_periods 정상표는 위치 그대로 = 내부 공란 보존.)

    2×n_periods 기준(엄격)인 이유: 주석번호 열 1개 추가(raw=n_periods+1) 같은 경우를 multicol 로
    오판하지 않기 위함. 압축은 내부 공란을 지우므로 정상표엔 위험 → 다열이 확실할 때만 켠다."""
    n_periods = 0
    max_amt = 0
    for tr in table_direct_rows(table):
        cells = _get_cells(tr)
        if not cells:
            continue
        p = len(_PERIOD_HDR_RE.findall(" ".join(cells)))
        if p:
            n_periods = max(n_periods, p)
        _, amts = _split_label_amounts(cells)
        if len(amts) > max_amt:
            max_amt = len(amts)
    n_periods = min(n_periods or 3, 3)          # report_lines 는 당기/전기/전전기(≤3)만 매핑
    return n_periods, (max_amt >= 2 * n_periods and n_periods >= 1)


@dataclass
class ReportLineRow:
    """report_lines 한 행의 추출 산출물(DB 비의존, 테스트 가능)."""
    corp_code: str
    rcept_no: str
    report_fiscal_year: int
    report_fiscal_period: str
    statement: str                        # BS/IS/CF
    basis: str | None
    label_raw: str
    col_index: int | None
    context_fiscal_year: int | None
    period_kind: str | None
    is_cumulative: bool
    value_won: int | None
    adecimal: int | None
    unit_source: str | None
    source_ref: str | None
    context_raw: str | None
    section_path: str | None = None       # 조상 라벨 경로(들여쓰기 stack)
    row_order: int | None = None
    depth: int | None = None
    node_role: str | None = None          # P/S/F — 순수 구조(다음 행 들여쓰기 비교). 소계 주장 아님
    table_seq: int | None = None          # 섹션 내 표 문서 순번. 정렬키=(table_seq, row_order)
    table_title: str | None = None        # 그 표의 원문 제목(위치 기록)
    col_label: str | None = None          # 열 헤더 원문(SCE 전용 — 열=자본 구성요소)
    # 셀 원문 문자열. **value_won 을 채우지 못한 칸에만** 넣는다(F1, 2026-07-31):
    # 단위를 확정하지 못했거나 비금액 열이라 원 단위로 환산할 수 없는 경우. 값이 채워진 칸은
    # 원문이 value_won 에서 복원되므로 NULL 로 둬 용량을 쓰지 않는다.
    value_raw: str | None = None
    # 헤더 판정 규칙 이름(F2, 2026-07-31). NULL = 규칙에 안 걸린 평범한 데이터 행.
    # 계층3 소비자는 기본적으로 `header_hint IS NULL` 로 거른다(fin2/layer3 가드).
    header_hint: str | None = None
    # R212(2026-10-02): 정확값. `value_won` 이 소수를 반올림한 정수일 때만 채운다(소수 EPS
    # 13.42 → value_won 13, value_exact 13.42). 정수 값이면 NULL — value_won 이 이미 정확하다.
    value_exact: Decimal | None = None
    # ── 표 단위 메타(F3, 2026-07-31) — **DB 의 행에는 안 들어간다.**
    #   `store_report_tables` 가 (rcept_no, statement, basis, table_seq) 로 묶어
    #   `report_tables` 한 행으로 적는다. 메모리에서만 행에 붙여 다니는 이유는 추출기 반환
    #   시그니처를 바꾸지 않기 위해서다(호출부가 여럿이다).
    unit_decl_raw: str | None = None
    unit_kind: str | None = None
    unit_inherited: bool = False
    # 표시통화(ISO 코드). **원화 표는 None** — 외화로 표시된 표만 채운다. 이것도 표 단위
    # 사실이라 report_tables.currency 로 간다(행마다 반복하지 않는다).
    # 행 수준에서 "이 값이 원화가 아니다"는 `unit_source='fx_declared'` 로 알 수 있다.
    currency: str | None = None

    def as_row(self) -> dict:
        """SQLAlchemy bulk insert 용 dict (ReportLine 컬럼명 기준)."""
        return {
            "corp_code": self.corp_code,
            "rcept_no": self.rcept_no,
            "report_fiscal_year": self.report_fiscal_year,
            "report_fiscal_period": self.report_fiscal_period,
            "statement": self.statement,
            "basis": self.basis,
            "section_path": self.section_path,
            "row_order": self.row_order,
            "depth": self.depth,
            "node_role": self.node_role,
            "table_seq": self.table_seq,
            "table_title": self.table_title,
            "label_raw": self.label_raw,
            "col_index": self.col_index,
            "col_label": self.col_label,
            "context_fiscal_year": self.context_fiscal_year,
            "period_kind": self.period_kind,
            "is_cumulative": self.is_cumulative,
            "value_won": self.value_won,
            "value_raw": self.value_raw,
            "value_exact": self.value_exact,
            "header_hint": self.header_hint,
            "adecimal": self.adecimal,
            "unit_source": self.unit_source,
            "source_ref": self.source_ref,
            "context_raw": self.context_raw,
        }


def _assign_section_paths(rows, statement: str) -> dict[int, str | None]:
    """표 내 행들(표 등장 순서)에 section_path 부여 — **순수 구조(들여쓰기) 판단, 값 판단 아님**.

    indent-stack: 각 행의 raw_indent(원문 선행 공백)로 조상 헤더 체인을 만든다. 자기보다 같거나
    더 들여쓴 스택 항목을 pop 하면 남는 것이 '더 얕은(=상위) 헤더'들이다. 그 체인 = section_path.
    → 금융업 이중섹션(유동자산 288.7B / 금융업자산 2.1B)이 **구조로 구분**된다.

    ★ 자산/부채/자본 같은 top 라벨을 **주입하지 않는다**. K-IFRS 재무상태표는 그 최상위 계정을
    원문에 실제 행(예 '자산' ind0)으로 두므로 스택이 자동으로 '자산>유동자산' / '자산>금융업자산'
    을 만든다(충실전사). 원문에 top 행이 없는 서식은 접두 없이 '유동자산'/'금융업자산' 이 되며
    그래도 이중섹션은 구분된다. **총계 경계·자산/부채/자본 하드코딩 없음** = 값·의미 판단 배제.
    합산·top 귀속은 계층3 몫(여기선 위치만 기록).

    반환: {id(row): section_path or None}. (같은 표 내 row 객체는 서로 다른 id.)
    statement 인자는 향후 IS/CF 전용 처리 여지를 위해 유지(현재 분기 없음 — 순수 구조 동일 적용).
    """
    paths = _indent_stack_paths([(r.raw_indent, r.account_name) for r in rows])
    return {id(row): path for row, path in zip(rows, paths)}


def _indent_stack_paths(items: list[tuple[int, str]]) -> list[str | None]:
    """[(raw_indent, label)] → 각 항목의 조상 체인('A>B'). **알고리즘 단일 출처.**

    `_assign_section_paths`(본류 RowData)와 `_emit_eps_lines`(원본 `<TR>`)가 **같은**
    들여쓰기 규칙을 써야 한다 — R144 가 "두 경로가 같은 판정을 각자 구현하면 갈린다"를
    이미 증명했다(EPS 경로와 본류가 각자 기간열을 골라 값이 어긋난 건). 그래서 스택
    자체를 여기로 빼고 양쪽은 어댑터만 갖는다.
    """
    stack: list[tuple[int, str]] = []   # [(raw_indent, label)]
    out: list[str | None] = []
    for ind, label in items:
        while stack and stack[-1][0] >= ind:
            stack.pop()
        out.append(">".join(lbl for _, lbl in stack) if stack else None)
        stack.append((ind, label))
    return out


def _classify_positions(rows) -> dict[int, str]:
    """각 행의 node_role(P/S/F) — **다음 행과의 raw_indent 비교만**. 텍스트를 보지 않는다.

        P : 다음 행이 더 깊다  → 자식을 거느린 행. 예 `자산 288,712` 밑에 유동/비유동자산
        S : 다음 행이 더 얕다 or 표 끝 → 형제 run 을 닫는 행. 예 `자산총계`
        F : 다음 행이 같은 깊이 → 형제 중간. 예 IS 의 `매출총이익`

    배타적·전수 분류라 모든 행이 정확히 하나를 받는다. "소계인가"를 주장하지 않는다 —
    들여쓰기에서 기계적으로 나오는 사실만 기록하고, 해석은 계층3 몫(ReportLine docstring 참고).
    """
    out: dict[int, str] = {}
    for i, row in enumerate(rows):
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt is None or nxt.raw_indent < row.raw_indent:
            out[id(row)] = "S"
        elif nxt.raw_indent > row.raw_indent:
            out[id(row)] = "P"
        else:
            out[id(row)] = "F"
    return out


def _row_to_line(
    *, row, col_idx, amount, basis, period_kind, statement,
    corp_code, rcept_no, report_fiscal_year, report_fiscal_period,
    unit, section_code, section_path, node_role, table_seq, table_title,
    unit_source="declared", currency=None, unit_decl_raw=None, value_raw=None,
) -> ReportLineRow:
    ctx_fy = report_fiscal_year - col_idx
    is_cumulative = period_kind == "duration" and report_fiscal_period != "FY"
    return ReportLineRow(
        corp_code=corp_code,
        rcept_no=rcept_no,
        report_fiscal_year=report_fiscal_year,
        report_fiscal_period=report_fiscal_period,
        statement=statement,
        basis=basis,
        section_path=section_path,
        label_raw=row.account_name,           # ★ 정규화 없음 — 원문 그대로(text.py acode 와 다름)
        col_index=col_idx,
        context_fiscal_year=ctx_fy,
        period_kind=period_kind,
        is_cumulative=is_cumulative,
        value_won=amount,
        value_raw=value_raw,                  # R160: printed text of an unreadable cell (value NULL)
        adecimal=_adecimal_from_unit(unit),
        # 미선언 표는 호출측에서 이미 스킵됐다. 'fx_declared' 는 **표시통화 금액 그대로**라는
        # 뜻이다(원화 환산 아님) — 통화 코드는 report_tables.currency.
        unit_source=unit_source,
        source_ref=f"{section_code}/{row.account_name[:80]}"[:180],
        context_raw=_synth_acontext(basis, period_kind, col_idx, ctx_fy, statement),
        row_order=row.row_order,
        depth=row.raw_indent,                 # 원문 들여쓰기(전각공백 수) — 구조 그대로
        node_role=node_role,
        table_seq=table_seq,
        table_title=table_title,
        # 본문은 열별 판정을 하지 않는다(열=기간). 표가 적은 선언 원문만 표 메타로 남긴다(F3).
        unit_decl_raw=unit_decl_raw,
        unit_kind=None,
        currency=currency,
    )


# ★EPS(주당손익) 오판 가드(2026-08-15) — 라벨의 "주당" 부분문자열만으로 EPS 여부를
# 판정하면 "지배주주당기순이익(손실)"/"비지배주주당기순이익"(=지배+주주+당기순이익,
# 우연히 "주당" 부분문자열이 생김) 같은 NI귀속(총액, 원 단위) 라벨이 EPS(원/주)로
# 오판된다 — "보통주주당이익"(=보통주+주당이익, 진짜 EPS) 과 문자열 레벨에서 원리적으로
# 구분 불가(라벨 텍스트 규칙으로는 못 가른다, 실측 확인). 대신 파싱된 금액의 **크기**로
# 가른다 — 진짜 EPS(원/주)는 실측 최댓값이 5,890,065원(2015년 이후·깨끗한 라벨·알려진
# 오판 회사 제외, 약 75,000행 모집단, `docs/plans/gate_b_controlling_ni_groupbc_
# kbimetal_eps_label_trap_fix_design_2026-08-15.md` §3-A)이라 1,000만원이면 1.7배
# 여유. NI귀속 오판값은 억~수백억원대라 자릿수가 수십~수천 배 차이 나 안전하게 갈린다.
# 금액이 상한을 넘으면 EPS 취급을 포기하고 본류(_emit_section_lines)로 흘려보낸다(결측
# 판단 없이 기존 정상 라벨매칭에 위임 — 새 "선택" 로직 아님, 게이트만 좁힘).
_EPS_MAX_PLAUSIBLE_WON = 10_000_000


# R285 - a row whose every printed amount cell carries its own won suffix ('188원', '(89원)',
# '(2,564)원') was read without the table multiplier (R149/R179), so its adecimal must say won too;
# inheriting the table's 백만원 made a 188-won EPS render as 0 in the review CSV (흥국화재 2013-2023).
_WON_SUFFIX_CELL_RE = re.compile(r"\d[\d,.\s]*\)?\s*원\s*\)?$")


def _row_prints_won(row) -> bool:
    cells = [c.strip() for c in (row.raw_amounts or []) if c and c.strip() not in ("", "-")]
    return bool(cells) and all(_WON_SUFFIX_CELL_RE.search(c) for c in cells)


def _looks_like_eps_amounts(amounts) -> bool:
    """파싱된 금액들이 EPS(원/주)치고 비현실적으로 크면 False. 값이 전부 없으면(None)
    판단 불가 → 보수적으로 True(기존 동작 유지, 결측>오염 — 짐작 말고 기존 경로 유지)."""
    present = [a for a in amounts if a is not None]
    if not present:
        return True
    return all(abs(a) <= _EPS_MAX_PLAUSIBLE_WON for a in present)


# ★R145(2026-09-19) — EPS 행 판정을 `"주당"` 부분문자열에서 **구조 패턴**으로 교체.
#
# R27(위 `_EPS_MAX_PLAUSIBLE_WON` 주석)은 "`지배주주당기순이익` 과 `보통주주당이익` 은
# 라벨 텍스트로 원리적으로 구분 불가"라고 결론내고 값 크기 게이트만 남겼다. **실측으로
# 뒤집혔다** — `주당` **뒤**를 보면 갈린다(설계문서 §2-2):
#     보통주주당이익        → 주당 + '이익'        = EPS
#     지배주주당기순이익    → 주당 + '기순이익'    = 총액(지배+주주+당기순이익)
# `기` 단독을 수익어 목록에 넣지 않는 것이 이 구분의 핵심이다. 반대로 `기본주당기순이익`
# 은 `기본` 접두(A)로 EPS 가 된다.
#
# 2015+ `report_lines` 363,565행 기준 A∪B 커버리지 99.982%(미커버 65행/8종),
# 함정 배제 7/7. 근거·측정 재현법: `docs/plans/eps_label_structural_rule_r145_design_
# 2026-09-19.md` §2~§3.
#
# ★자간 공백을 먼저 제거하고 매칭한다 — 옛 강조체가 `주 당 순 이 익`처럼 글자마다
#   공백을 넣는다(R111 실측).
_EPS_METHOD_RE = re.compile(r"(기본|희석).{0,8}주당")        # A) 산정방식 선행
_EPS_PROFIT_RE = re.compile(                                  # B) 수익어 후행
    r"주당(계속영업|중단영업|계속사업|중단사업|분기|반기|당기|연결|별도)?"
    r"(순이익|순손익|순손실|이익|손익|손실)")

# R378 (2026-11-22) — the boundary moved from FY2015 to FY2014 (docs/rules/10_layer2_parse.md R378).
#   FY2014 K-IFRS filings print the same 주당이익 layouts; with the gate closed the EPS path emitted
#   the right row AND the main path emitted a x10^6 ghost copy (SK텔레콤 20141114001414), the R239
#   `계속영업` children were multiplied by the table unit (LS 20150331003634), and `지배기업주주당기순이익`
#   (net income) was read as EPS and left unmultiplied. Measured on 7,043 FY2014 filings: 30 change,
#   none loses a printed value. FY2013 and earlier stay closed (not measured; text below still applies).
#
# ★(원래 근거, R145) 적용 경계는 2015+ 였다. pre-2015 는 **적용하면 안 된다**(설계문서 §4, 전수 측정):
#   · 새 규칙이 "EPS 아님"으로 돌리는 진짜 EPS 가 1,834행/204종(2.2%) — 회귀.
#   · 새 규칙이 EPS 로 끌어오는 K-GAAP 통짜 블럽이 11,519행/7,350종 — 신규 오염.
#     ('ⅩⅢ. 당기순이익주당 경상이익: 주당 순이익  :' 류 = R28 이 본류에 위임해 둔 패턴)
#   pre-2015 는 서식 자체가 다른 별개 트랙이라는 기존 아키텍처(R13 `legacy_pre2015.py`)
#   와도, 계층2 캠페인 era 게이트와도 일치한다. `_PRE2015_ROUTING_MAX_FY`(=2010) 와는
#   **다른 경계**다 — 저쪽은 파서 라우팅, 이건 라벨 관행 경계라 값을 공유하지 않는다.
_EPS_STRUCTURAL_RULE_MIN_FY = 2014


def _in_eps_section(section_path: str | None) -> bool:
    """조상 체인 **어디에라도** `주당` 이 있는가 = 원문이 스스로 밝힌 EPS 절 안인가.

    말단만이 아니라 체인 전체를 보는 이유(실측, 설계문서 §6-2): EPS 헤더가 조부모이고
    말단은 `계속영업` 인 서식(`주당이익(단위 : 원)>계속영업`)이 흔하다 — 말단만 보면
    97.54%, 체인 전체면 98.89%.
    """
    return bool(section_path) and "주당" in section_path


# R239 — a bare `계속영업` / `중단영업` / `계속영업과 중단영업` row (whitespace already stripped)
# printed under a 기본/희석 주당이익 header. The row carries neither `주당` nor a unit declaration,
# so `E` does not see it, and the IS table's own unit (백만원) used to be applied to a won-per-share.
_EPS_CONTINUING_CHILD_RE = re.compile(
    r"^(?:\d+\.)?(?:계속|중단)(?:영업|사업)(?:과(?:계속|중단)(?:영업|사업))?$")


_EPS_SHARE_CLASS_RE = re.compile(r"^(?:\d+\.)?(?:보통주|우선주)$")


def _is_bare_eps_heading(part: str) -> bool:
    """R379 — a section title that is itself a 주당이익 heading without the 기본/희석 qualifier
    (대한전선 `주당이익` > `계속영업과 중단영업`). Net-income labels that merely contain `주주당`
    (`지배기업주주당기순이익`) are not EPS headings."""
    s = strip_cell_whitespace(part)
    return "주당" in s and "주주당" not in s and bool(_EPS_PROFIT_RE.search(s))


def _is_eps_continuing_child(label: str, section_path: str | None) -> bool:
    """R239 — an EPS child row without `주당` and without its own unit declaration.

    a) `계속영업`류 under a 기본/희석 주당이익 header;
    b) `보통주`/`우선주` under a 주당이익 section whose title declares 원 (`주당이익(단위:원)`).
    """
    if not section_path:
        return False
    if _EPS_CONTINUING_CHILD_RE.match(label) and any(
            _EPS_METHOD_RE.search(part) or _is_bare_eps_heading(part)
            for part in section_path.split(">")):
        return True
    return bool(_EPS_SHARE_CLASS_RE.match(label)) and any(
        "주당" in part and detect_unit_declaration(part) == 1
        for part in section_path.split(">"))


def _eps_headerless_toplevel(section_path: str | None, *, table_has_eps_header: bool,
                             prev_toplevel_label: str | None) -> bool:
    """`D` — EPS 절 제목이 없는 표의, 포괄손익 총계 바로 뒤 최상위 행인가."""
    return (not table_has_eps_header and section_path is None
            and bool(prev_toplevel_label) and "포괄" in prev_toplevel_label)


def _is_eps_label(label: str, *, section_path: str | None,
                  report_fiscal_year: int,
                  table_has_eps_header: bool = True,
                  prev_toplevel_label: str | None = None) -> bool:
    """이 라벨이 EPS(주당손익) 행인가 — EPS 경로와 본류가 **공유하는 단일 판정**.

    `(A 또는 B) 또는 (C 그리고 '주당') 또는 (D 그리고 '주당')`.

    ★`C`/`D` 단독으로는 인정하지 않는다 — EPS 절 아래 섞여 들어온 주식수·비율 행까지
      EPS 가 될 수 있다. 실측상 보수화 비용은 0 이다(설계문서 §6-2: `C` 단독으로만
      걸리는 4행이 전부 라벨에 `주당` 을 포함).
    ★`C` 를 **필수**로 걸지도 않는다 — EPS 섹션 헤더가 아예 없는 표가 0.68% 있고
      (18/25 는 단위 선언조차 없다). 그 구간을 받치는 것이 `D` 다(아래).

    ★`D`(2026-09-19, 사용자 제안) — **EPS 섹션 헤더가 없는 표에 한해**, 최상위 행
      (조상 없음)이면서 **직전 최상위 행이 포괄손익 총계**인 `주당` 라벨을 EPS 로
      인정한다. 사용자 관찰: 섹션이 없는 서식은 EPS 행이 표의 최종 총계(총포괄손익류)
      **바로 뒤에 최상위로** 붙는다 — 실측 10개사 41행 전부에서 성립:

          코리안리    `Ⅹ. 반기연결총포괄이익` → 연결기본주당이익
          현대엘리베이터 `총포괄손익`          → 기본및희석주당이익(손실)
          DSC        `Ⅷ.당기총포괄이익(손실)` → Ⅸ.주당손익
          천일고속     `ⅩlV. 총포괄손익`      → 1. 기본주당이익(손실) (단위 : 원)
          GMI벤처     `IX. 당기총포괄이익`     → X. 주당손익 / 기본 및 희석주당순이익

      반대로 **함정(총액) 라벨은 당기순이익/귀속 절 쪽에 붙는다**. 그래서 앵커가 둘을
      가른다 — `지배주주당기순이익` 은 `당기순이익` 뒤(또는 `…의 귀속` 아래)에 오지
      `총포괄손익` 뒤에 오지 않는다.

      ★**앵커 조건은 뺄 수 없다.** 한때 "헤더 없음 + 최상위"로만 좁히려 했으나,
        그러면 `지배주주당기순이익` 이 최상위로 놓인 표에서 총액을 EPS 로 삼켜
        **본류에서 유실**시킨다(회귀 테스트
        `test_non_eps_row_with_judang_substring_is_not_lost_from_main_path` 가 잡음).
        앵커를 `포괄` 로 좁히면 그 행의 앵커가 `당기순이익` 이라 D 가 안 걸린다.

      ★앵커를 `순이익` 까지 넓히지 않는 이유가 바로 그것이다 — 넓히는 순간 위 함정이
        다시 들어온다. 거짓 음성(기타포괄손익이 없어 EPS 가 `당기순이익` 뒤에 오는
        서식)은 감수한다. 그런 행도 A∪B 가 받고 있고, D 는 어디까지나 **안전망**이다.

      안전성 실측: 2015+ 에서 A∪B 가 거부하는 라벨을 가진 **필링 80건 전수**에
      "헤더 없는 표 + 최상위 + A∪B 실패" = **0건**. 표본 1,011필링에서도 헤더 없는
      표의 비-EPS `주당` 행 = 0행. 알려진 함정은 전부 헤더 있는 표에만 산다
      (피에스케이 `지배주주당기총포괄이익`·한화 `지배기업주주당기순이익(손실)` 포함).

      ★**지금 이 조건으로 새로 구제되는 행은 0** 이다(A∪B 가 헤더 없는 25행을 이미
        전부 덮는다). 넣는 이유는 **안전망** — 헤더도 단위 선언도 없는 이 0.68%
        구간은 A∪B 가 유일한 방어선이고 그 미커버율이 0.018%(65행/8종)다.

    table_has_eps_header: 이 표에 **금액 없는 `주당` 행**(= EPS 절 제목)이 있는가.
        호출측이 표 단위로 한 번 계산해 넘긴다. 기본값 True = `D` 비활성(보수적).
    prev_toplevel_label: 이 행 앞의 가장 가까운 **최상위** 행 라벨(없으면 None).

    ★`E`(R147, 2026-09-20, 두산에너빌리티 계층2 원문대조에서 발견) — 라벨 자체에
      `주당` 이 없어도, **조상 체인이 EPS 절이고(`C`) 이 행 자신이 원(₩)을 명시
      선언했다면** EPS 자식행으로 인정한다. 실측(00159616 두산에너빌리티
      `20191114002511` 등 5건): `기본주당이익(손실)`/`희석주당이익(손실)` 아래에
      계속영업/중단영업 세부이익이 **같은 라벨을 반복**해 한 단계 더 들여쓰기로만
      나타난다(`　기본주당이익(손실) (단위 : 원)` → `　　계속영업이익(손실) (단위 :
      원)`) — 이 자식 라벨엔 `주당` 이 전혀 없다. `C` 단독 인정을 안 하는 이유
      (문서 상단 — 주식수·비율 행 오염)는 여기서 원(₩) 명시 선언을 **추가로** 요구해
      회피한다: 주식수·비율 행은 원(₩)을 선언하지 않는다(주/%.). 같은 라벨("계속영업
      이익(손실)")이 EPS 절 밖(본문 손익계산서)에도 있지만 그쪽은 `(단위 : 원)`
      인라인 선언이 없다 — `E` 는 그 본문 행까지 삼키지 않는다.
      ★이 자식 라벨은 `extract_rows` 의 '단위표기' 헤더규칙(`(단위 :` 매치)에 걸려
      본류 `table_rows` 에는 애초에 없다 — `E` 는 원본 `<TR>` 을 도는
      `_emit_eps_lines` 안에서만 실효를 갖고, 본류 호출(line~1077)에서는 이 조건이
      항상 거짓이라(그 라벨이 `table_rows` 자체에 없음) 부작용이 없다.
    """
    if report_fiscal_year < _EPS_STRUCTURAL_RULE_MIN_FY:
        # pre-2015 는 기존 동작 **그대로** — 원문 라벨의 literal 부분문자열(위 상수 주석).
        # 아래처럼 공백을 제거하면 그 자체로 게이트가 넓어지므로 경계 아래로는 안 넘긴다.
        return "주당" in label
    # ★공백 제거를 `주당` 확인보다 **먼저** 한다 — 옛 강조체 `주 당 순 이 익`(R111)은
    #   literal `주당` 을 갖지 않아, 순서가 뒤면 구조 규칙에 닿기도 전에 탈락한다.
    s = strip_cell_whitespace(label)
    if "주당" not in s:
        # `E` — 라벨엔 `주당` 이 없어도 EPS 절 자식이면서 원(₩)을 스스로 선언한 행.
        return ((_in_eps_section(section_path) and detect_unit_declaration(label) == 1)
                or _is_eps_continuing_child(s, section_path))
    return bool(_EPS_METHOD_RE.search(s) or _EPS_PROFIT_RE.search(s)
                or _in_eps_section(section_path)
                or _eps_headerless_toplevel(
                    section_path, table_has_eps_header=table_has_eps_header,
                    prev_toplevel_label=prev_toplevel_label))


# ★K-GAAP 구서식(00269852류) "헤드라인 순이익 + 괄호 안 EPS 노트" 통짜라벨
# 목록(2026-08-15, R28). 이 행들은 '주당' 부분문자열 때문에 EPS 경로로
# 들어오지만 실제로는 그 표의 헤드라인 당기순이익 행이다 — EPS 로 emit 하지
# 않고 본류(_emit_section_lines)가 표 단위를 적용해 일반 행으로 전사하게
# 넘긴다(R27 과 같은 계열, 단 값크기로는 못 걸러 curated 키를 쓴다).
#
# 키는 rcept_no 단독이 아니라 (rcept_no, statement, basis, table_seq,
# label_raw) 5-튜플이다 — rcept_no 단독 키를 시도했다가 **같은 표 안에
# 별개의 정상 EPS 행이 같이 있는 필링 2건을 실측으로 발견**(설계문서 §4-B
# 6번), 그 행까지 잘못 건드릴 뻔했다.
#
# ★블랭킷 규칙 아님 — 이 집합 밖의 EPS 행(정상 168,579건 포함, 같은 표
# 안의 형제 정상 EPS 행 포함)은 기존 동작 그대로다(설계문서 §2 실측: 일반규칙은 위험).
# 생성: scripts/purge_eps_curated_false_positives_2026-08-15.py (설계문서 §8 Phase 1)
# 데이터: fin2/extract/data/eps_kgaap_headline_not_eps_keys_2026-08-15.json
# 설계문서: docs/plans/report_lines_eps_kgaap_legacy_label_unit_fallback_fix_design_2026-08-15.md
_EPS_KGAAP_KEYS_PATH = (
    Path(__file__).resolve().parent / "data" / "eps_kgaap_headline_not_eps_keys_2026-08-15.json"
)


def _load_kgaap_keys() -> frozenset[tuple[str, str, str, int, str]]:
    # 데이터파일 유실을 침묵 무효화로 넘기면 백필이 조용히 아무것도 안 하게
    # 된다 — 실패 시 예외를 그대로 올린다(설계문서 §8 Phase 2-2).
    with open(_EPS_KGAAP_KEYS_PATH, encoding="utf-8") as f:
        raw_keys = json.load(f)
    return frozenset(
        (rcept_no, statement, basis, int(table_seq), label)
        for rcept_no, statement, basis, table_seq, label in raw_keys
    )


_EPS_KGAAP_HEADLINE_NOT_EPS_KEYS: frozenset[tuple[str, str, str, int, str]] = _load_kgaap_keys()


def _q1_cumulative_proved_equal_to_three_month(header_cols, table_rows) -> bool:
    """★R154 — 이 표가 **스스로** "Q1 에서는 3개월 = 누적"임을 증명하는가.

    R116 은 같은 상황(Q1 인데 누적 칸이 공란)을 rcept 예외목록으로만 좁혀 처리했다.
    그 이유는 "실측이 두 필링에서만 확인됐다"였지 등식이 의심스러워서가 아니다 —
    1분기는 정의상 연초부터 분기말까지의 누적이 곧 그 3개월 자체다.

    예외목록은 같은 서식을 쓰는 다른 회사·연도를 계속 흘린다. 실측: 기아
    20240516001819(2024Q1) 연결·별도 IS 에서 EPS 행이 통째로 결측이었다(camp_run
    캠페인 이슈#20). 그 표는 EPS 행만 누적 칸이 공란이고 **나머지 전 행이 3개월과
    누적에 똑같은 값을 적어 등식을 스스로 증명**한다:

        매출액  26,212,851 | 26,212,851 | 23,690,660 | 23,690,660
        기본주당이익  7,125 |     (공란) |      5,323 |     (공란)   ← 유실

    그래서 rcept 목록 대신 **표 자신의 증거**로 판정한다: 3개월과 누적이 둘 다 실값인
    행이 하나 이상 있고, 그런 행이 **예외 없이 전부 같은 값**이면 증명된 것으로 본다.
    반례가 하나라도 있으면(3개월 ≠ 누적) 즉시 거짓 — 그 표는 애초에 이 축이 아니다.
    이 판정은 R6("서로 다른 값 중 하나를 짐작하지 않는다")를 거스르지 않는다: 짐작이
    아니라 필링 자신이 적어 둔 등식을 읽는 것이다.

    호출측이 `report_fiscal_period == "Q1"` 을 이미 확인한 뒤에만 부른다(등식은 Q1
    에서만 성립 — H1/Q3 는 3개월 ≠ 누적).
    """
    if not header_cols or not table_rows:
        return False
    by_rank: dict[int, dict[str, list[int]]] = {}
    for hc in header_cols:
        if hc.is_note or hc.subtype not in ("three_month", "cumulative"):
            continue
        by_rank.setdefault(hc.period_rank, {}).setdefault(hc.subtype, []).append(
            hc.position)
    pairs = [(v["three_month"], v["cumulative"]) for v in by_rank.values()
             if v.get("three_month") and v.get("cumulative")]
    if not pairs:
        return False

    witnesses = 0
    for row in table_rows:
        amounts = getattr(row, "amounts", None) or []
        for tm_pos, cum_pos in pairs:
            tm = [amounts[p] for p in tm_pos
                  if p < len(amounts) and amounts[p] is not None]
            cum = [amounts[p] for p in cum_pos
                   if p < len(amounts) and amounts[p] is not None]
            if not tm or not cum:
                continue                      # 한쪽이 공란인 행은 증거가 못 된다
            if set(tm) != set(cum):
                return False                  # 반례 — 이 표는 등식을 안 지킨다
            witnesses += 1
    return witnesses > 0


class _EpsAmount(int):
    """R212: a rounded EPS amount that remembers its exact value (`exact`, None when integral).

    It is an `int`, so column selection (`select_by_header_columns`, cum_map, position picks)
    handles it unchanged; the emit site reads `.exact` into `value_exact`."""
    exact: Decimal | None = None


def _parse_eps_amount(cell: str, unit: int) -> _EpsAmount | None:
    if _te._R270_SPLIT_SINGLE_DIGITS:
        cell = _te._join_single_digit_fragments(cell)    # R270: `9` + `6` printed apart = 96
    exact = parse_amount_decimal(cell, unit)
    if exact is None:
        return None
    a = _EpsAmount(int(exact.to_integral_value(rounding=ROUND_HALF_UP)))
    a.exact = fractional_or_none(exact)
    return a


# R218 — two EPS lines (e.g. 경상이익 / 순이익) sit in ONE source row, and the filer's XML joined each
# pair of values into a single cell ("182" + "182" -> "182182"). Only the unambiguous shape is
# split: the label names exactly two EPS items, no per-period text is embedded in the label, and
# EVERY amount cell of the row is an integer made of two identical halves.
_EPS_ITEM_RE = re.compile(r"주당\s*(?:\S{0,4}?)(?:경상|순|계속|분기|반기|당기)?\s*(?:이익|손익|손실)")
_EPS_SECTION_HEADER_RE = re.compile(
    r"^[\sA-Za-z0-9Ⅰ-ⅿ.\-\[\]]*주당(?:순이익|손익|이익)(?:\(손실\))?(?:\(주석\d+\))?(?=기본|희석|주당|1\.|\(Profit)")
_EPS_EMBEDDED_PERIOD_RE = re.compile(r"\d\s*원|제\s*\d+\s*기")


def _eps_label_has_two_items(label: str) -> bool:
    flat = strip_cell_whitespace(label)
    if _EPS_EMBEDDED_PERIOD_RE.search(flat):
        return False
    # A leading section header ("XI. 주당순이익 기본주당순이익 희석주당순이익") is not a value row.
    flat = _EPS_SECTION_HEADER_RE.sub("", flat, count=1)
    items = [m.group(0) for m in _EPS_ITEM_RE.finditer(flat)]
    # Two DIFFERENT lines only (one 경상/계속사업 line + one 순이익 line). "기본주당이익 및
    # 희석주당이익" is ONE value printed under a combined label, so its cell must not be split.
    return len(items) == 2 and sum(("경상" in i or "계속" in i) for i in items) == 1


def _halve_doubled_eps_amounts(amounts):
    """Return `amounts` with each value replaced by one half when every present value is a
    non-fractional integer whose digits are two identical halves; otherwise return it unchanged."""
    present = [a for a in amounts if a is not None]
    if not present:
        return amounts
    halves = []
    for a in present:
        if getattr(a, "exact", None) is not None:
            return amounts
        digits = str(abs(int(a)))
        n = len(digits)
        if n < 2 or n % 2 or digits[: n // 2] != digits[n // 2:] or digits[0] == "0":
            return amounts
        halves.append(int(digits[: n // 2]) * (-1 if a < 0 else 1))
    it = iter(halves)
    return [None if a is None else _EpsAmount(next(it)) for a in amounts]


_EPS_NUMBERING_CELL_RE = re.compile(r"^(?:[0-9]{1,2}|[IVXivx]{1,5}|[\u2160-\u216b]{1,2})?[.)]?$")


def _eps_drop_leading_numbering_cell(cells: list[str]) -> list[str]:
    """R389 - a statement table that keeps its row numbering in its own first column
    (`['XVI.', '주당순이익(손실) (단위 : 원)']`, `['', '기본 및 희석 주당순이익(손실)', '', '', '305', ...]`)
    puts the label in the SECOND cell. The EPS path read `cells[0]` as the label, so it never
    saw that row, and the main path emitted it with the table unit (305 won -> 305,000,000).
    Drop the numbering cell (empty or a bare numeral) only when the next cell is a '주당' label."""
    if (len(cells) > 1 and _EPS_NUMBERING_CELL_RE.match(cells[0].strip())
            and "주당" in cells[1]):
        return cells[1:]
    return cells


def _eps_row_declares_won(label: str, source: str) -> bool:
    """R390: the row's own label declares won ('...주당이익(손실)(단위:원)'), so its printed cells
    are won per share however large they are. The magnitude gate (_EPS_MAX_PLAUSIBLE_WON) exists
    for rows with NO such declaration; with one, the printed value is what the layer keeps."""
    return source == "declared" and detect_unit_declaration(label) == 1 and "주당" in label


def _eps_multicol_periods(table, cum_map, header_cols) -> int | None:
    """R389: the period count when the table prints several cells per period and no header grid or
    cumulative map picks the columns (else None)."""
    if cum_map is not None or header_cols is not None:
        return None
    n_periods, multicol = _detect_period_layout(table)
    return n_periods if multicol else None


def _emit_eps_lines(table, *, emit, basis, statement, corp_code, rcept_no,
                    report_fiscal_year, report_fiscal_period,
                    table_seq=None, table_title=None,
                    cum_map: dict[int, int] | None = None,
                    header_cols=None,
                    q1_cum_blank_use_3m: bool = False,
                    multicol_periods: int | None = None) -> set[str]:
    """주당손익(EPS) 행을 **per-row 단위**로 전사한다(IS 표 전용).

    ★반환값(R144) = 본류에서 **빼도 안전한** 행의 라벨 집합 = 이 함수가 전사했고 + 그 표가
    '주당' 라벨에 **원(₩) 단위를 명시 선언**한 것(헤더행 'XIII…주당이익(단위: 원)' 또는 행
    자신). 왜 이게 필요한가 — 두 경로가 각자 `_looks_like_eps_amounts()` 를 부르는데 넘기는
    금액의 **스케일이 서로 달라서**(여기는 행 인라인 단위=원, 본류는 표 단위를 이미 곱한 값)
    표가 백만원 선언이면 같은 행을 두고 판정이 갈렸다 — EPS 8,817원이 본류에선
    8,817,000,000원으로 보여 상한(`_EPS_MAX_PLAUSIBLE_WON`)을 넘고, 그래서 본류가 "EPS
    아님"으로 판단해 **백만원 단위 유령 중복행**을 하나 더 만들었다(실측 확정: 삼성생명
    17개 필링 연결/별도 전 기간).

    ★왜 "전사한 것 전부"가 아니라 **선언 증거가 있는 것만** 돌려주나 — 백만원 표에서는
    금액 크기로 진짜 EPS와 NI귀속 오판 행(R27 '지배주주당기순이익' = 지배+주주+당기순이익)을
    가를 수 없다(둘 다 원문 표기가 백만 단위 소액). 증거 없이 본류에서 빼면 그 NI 총액이
    **통째로 사라진다**. 그래서 이 집합은 본류의 기존 게이트에 **더해서만** 쓴다 — 기존보다
    빠지는 행이 늘지 않는다(중복만 준다).

    ★ 왜 별도 처리인가: 주당이익 라벨은 '계속영업기본주당이익 (단위 : 원)' 처럼 **행 자체에 단위**를
    달고 있어 (a) `_is_header_cell` 이 '단위:' 로 헤더 오인해 드롭하고, (b) 표 단위(천원/백만원)를
    적용하면 원(₩)/주 값이 배로 오염된다. 그래서 표 본류에서 '주당' 행은 건너뛰고(_emit_section_lines),
    여기서 **라벨 인라인 단위(없으면 원=1)**로 직접 파싱해 담는다. context_fiscal_year 는 당기/전기로
    매핑(재무제표 컬럼과 동일)하되, 값은 원(₩)/주 그대로.

    ★R85(2026-09-09) — `cum_map`: 호출측(`_emit_section_lines`)이 같은 표에서 이미 계산해둔
    `_interim_cumulative_cols()` 결과. H1/Q3 IS 표는 헤더가 [당기3개월,당기누적,전기3개월,전기누적]
    2단 구조인데, 이 함수는 그동안 그 구조를 모르고 **파싱 순서 앞 3개**를 그냥 [당기,전기,전전기]로
    라벨링했다 — 결과적으로 "당기"라는 이름으로 진짜 누적(반기·3분기 EPS)이 아니라 3개월(당분기 단독)
    값이 저장됐다(원문대조로 확정: 삼성전자 20250814003156 별도 기본주당이익 — 원문 411(3개월)/1,360
    (누적) 중 411이 "당기"로 저장, 반면 같은 필링 반기순이익은 cum_map 경로를 타 9,139,217(누적)로
    정확히 저장됨 — 두 라인의 컬럼선택 로직이 서로 달라 생긴 불일치). `cum_map`이 있으면(2단 헤더
    검출) 표 본류와 동일하게 '누적' 토큰이 붙은 컬럼만 위치 기준으로 골라 담는다 — FY/2단 미검출
    표는 기존 동작(앞 3개 위치순) 그대로."""
    trs = list(table_direct_rows(table))
    tr_cells = [_eps_drop_leading_numbering_cell(_get_cells(tr)) for tr in trs]
    # ★R173(2026-09-25) — 본류(`_emit_section_lines`)와 **같은 주석열 판정**. 안 넘기면
    #   '주석' 열의 단일 번호("21")가 첫 금액으로 잡혀 위치가 한 칸씩 밀린다: Q3 표
    #   [주석 21 | 3개월 277 | 누적 (118)] 에서 누적 대신 3개월 277 이 당기로, FY 표에선
    #   주석번호 자체(29·31)가 당기 EPS 로 적재됐다(아이큐어 20161129000515 별도 등,
    #   Gate B 148건 트리아지 중 발견). R144 교훈 — 같은 판정은 두 경로가 공유해야 한다.
    table_has_note_column = (_table_has_comma_note_column(tr_cells)
                             or _table_has_note_header(trs))

    # 이 표의 '주당' 라벨(헤더행 포함)이 원(₩)을 명시 선언했는가 — 위 docstring 참고.
    eps_unit_declared = any(
        c and "주당" in c[0] and detect_unit_declaration(c[0]) == 1 for c in tr_cells)

    # ★R145(2026-09-19) — 원문 들여쓰기로 이 표의 **섹션 트리**를 만든다(`section_path`).
    #   본류(`_emit_section_lines`)는 `_assign_section_paths` 로 이미 하고 있었지만 EPS
    #   경로는 못 보고 있었다: 본류는 `extract_rows` 산출물(RowData)에 `id()` 로 키잉하는데
    #   여기는 원본 `<TR>` 을 따로 훑기 때문에 **넘겨받아도 키가 안 맞는다**. 그래서 같은
    #   스택 알고리즘(`_indent_stack_paths`)을 `<TR>` 에 직접 적용한다.
    #
    #   ★원본 `<TR>` 위에서 만드는 것이 오히려 정확하다 — `extract_rows` 는 인라인 단위를
    #     단 행을 헤더로 판정해 버려서(`_header_rule_name` 의 '단위표기' 규칙) 하필
    #     `XV. 주당이익(단위:원)` 같은 **EPS 섹션 헤더를 통째로 드롭**한다. 그러면 들여쓰기
    #     스택이 직전 섹션(`포괄손익의 귀속`)을 EPS 행에 물려준다(실측: 00160588
    #     20170515004474 연결IS). 여기선 그 필터가 없어 헤더가 살아 있다.
    section_paths = _indent_stack_paths(
        [(_first_cell_indent(tr), (c[0].strip() if c else ""))
         for tr, c in zip(trs, tr_cells)])

    # ★R145 `D` — 이 표가 EPS 절 제목(금액 없는 '주당' 행)을 갖고 있는가. 없으면
    #   최상위 '주당' 행을 EPS 로 인정한다(`_is_eps_label` docstring 의 `D` 참고).
    #   단위 배수는 1 로 판정한다 — 여기선 "값이 있느냐"만 보므로 배수가 무관하다.
    table_has_eps_header = any(
        c and "주당" in c[0]
        and not any(parse_amount(x, 1) is not None for x in c[1:])
        for c in tr_cells)

    # `D` 의 앵커 — 각 행 앞의 가장 가까운 **최상위**(조상 없음) 행 라벨.
    prev_top: list[str | None] = []
    _last_top: str | None = None
    for c, p in zip(tr_cells, section_paths):
        prev_top.append(_last_top)
        lbl = c[0].strip() if c else ""
        if lbl and p is None:
            _last_top = lbl

    emitted_labels: set[str] = set()
    eps_entries = []
    for tr, cells, sec_path, anchor in zip(trs, tr_cells, section_paths, prev_top):
        # R274 - `주당이익 / 기본주당순이익 / 희석주당순이익` stacked in one row with `172\n170` cells
        parts = (_te._split_parallel_stacked_row(cells[0], list(cells[1:]))
                 if _te._R274_STACKED_HEADING_ROW and cells and "주당" in cells[0]
                 and any("\n" in c for c in cells[1:]) else None)
        if parts:
            eps_entries.extend((tr, [lab] + cs, sec_path, anchor) for lab, cs in parts)
        else:
            eps_entries.append((tr, cells, sec_path, anchor))
    for tr, cells, sec_path, anchor in eps_entries:
        if not cells or not _is_eps_label(
                cells[0], section_path=sec_path,
                report_fiscal_year=report_fiscal_year,
                table_has_eps_header=table_has_eps_header,
                prev_toplevel_label=anchor):
            continue
        label = cells[0].strip()
        # ★R28 — K-GAAP 구서식 헤드라인 순이익 행(EPS 아님) → 본류에 위임.
        if (rcept_no, statement, basis, table_seq, label) in _EPS_KGAAP_HEADLINE_NOT_EPS_KEYS:
            continue
        # ★행 인라인 단위가 **외화**일 수 있다 — '계속영업기본주당이익(손실) (단위 : USD)'
        #   (실측 아남전자). 원화 배수가 없다고 1(원)로 가정하면 USD/주 값이 원/주 로 둔갑한다.
        #   표 경로와 같은 규약으로 fx 를 표시한다(2026-08-05).
        eps_cu = ColumnUnits.from_declaration(label)
        if eps_cu.kind == FX_ONLY:
            unit, eps_source, eps_currency = eps_cu.fx_mult, SRC_FX, eps_cu.currency
        else:
            unit, eps_source, eps_currency = (
                detect_unit_declaration(label) or 1, "declared", None)
        _, amt_cells = _split_label_amounts(cells, table_has_note_column)
        # 위치보존(라벨/주석컬럼 제외, 그 외 자리는 그대로) — cum_map 은 이 위치 기준.
        amounts_by_pos = [_parse_eps_amount(c, unit) for c in amt_cells]
        split_doubled = unit == 1 and _eps_label_has_two_items(label)
        if split_doubled:
            amounts_by_pos = _halve_doubled_eps_amounts(amounts_by_pos)
        present = [a for a in amounts_by_pos if a is not None]
        if not _looks_like_eps_amounts(present) and not _eps_row_declares_won(label, eps_source):
            # NI귀속류 오판 행 — EPS 로 emit 하지 않고 본류가 처리하도록 남겨둔다(아래
            # _emit_section_lines 의 대응 가드와 짝, 2026-08-15).
            continue
        if header_cols is not None:
            # ★R144 — 본류(`_emit_section_lines`)와 **같은 R88 헤더 그리드**로 기간열을
            #   고른다. 아래 cum_map 은 헤더 행의 논리열 위치(예 [3개월,누적,3개월,누적]
            #   =4칸)로 만들어지는데, 데이터 행은 값마다 빈칸이 끼어 8칸인 표가 있다 —
            #   그러면 위치가 어긋나 **당기누적 대신 당기3개월**이 당기로 담긴다(실측
            #   확정: 삼성생명 20230814002621 연결IS 기본주당이익 — 원문 당기누적 5,425
            #   인데 당3개월 1,489 가 당기로, 5,425 가 전기로 저장). 본류는 이미 이 표에서
            #   header_cols 를 우선 쓰고 있어 다른 라인은 정상이었다 — EPS 만 옛 추측
            #   경로에 남아 있던 것.
            # 위치 그대로(keep_all_amount_cells 규약과 동일) + **그리드 폭까지 패딩**.
            # 본류는 `extract_rows(num_cols=max(position)+1, keep_all_amount_cells=True)`
            # 가 짧은 행을 None 으로 채워주는데, 여기선 셀을 직접 잘라 쓰므로 같은 패딩을
            # 해줘야 한다 — 안 하면 ROWSPAN 등으로 물리 셀이 모자란 행에서
            # `select_by_header_columns` 가 `amounts[c.position]` 으로 범위를 벗어난다
            # (실측 IndexError: 20040330001459·20040601000173).
            n_grid = max((c.position for c in header_cols), default=-1) + 1
            grid_cells = cells[1:]
            if len(grid_cells) < n_grid:
                grid_cells = grid_cells + [""] * (n_grid - len(grid_cells))
            grid_amounts = [_parse_eps_amount(c, unit) for c in grid_cells]
            if split_doubled:
                grid_amounts = _halve_doubled_eps_amounts(grid_amounts)
            # ★R153(2026-09-20) — 본류와 **같은 예외 플래그**를 넘긴다. 안 넘기면
            #   R116/R120 예외 필링에서 EPS 행만 조용히 사라진다: 본류는 예외로
            #   3개월 값을 누적으로 채택해 정상 행을 싣는데, 여기서는 누적 칸이 공란이라
            #   `pairs` 가 비어 `continue` 로 빠지고, 그 직후 본류의 EPS 위임 가드가
            #   "EPS 처럼 보이면 무조건 건너뜀" 이라 본류도 안 싣는다 — **두 경로 사이
            #   틈으로 행이 증발**한다. 실측: 형지I&C 20150514004898(2015Q1) 연결·별도
            #   IS 에서 기본/희석/계속영업 주당이익 4행이 전부 결측(행 단위 결측 탐지기
            #   전수 센서스 2,528개사에서 적출). 같은 목록의 나머지 6건도 같은 증상이다.
            #   R144 의 교훈("같은 판정을 두 경로가 각자 구현하면 갈린다")이 열 선택
            #   **인자**에도 그대로 적용된다.
            pairs = list(select_by_header_columns(
                header_cols, grid_amounts, raw_amounts=grid_cells,
                allow_three_month_as_cumulative=_q1_cum_fill_on(
                    report_fiscal_period, rcept_no, q1_cum_blank_use_3m),
                zero_cumulative_is_blank=rcept_no in _Q1_CUM_PRINTED_ZERO_USE_3M_RCEPTS,
                prefer_last_of_two_as_cumulative=(
                    rcept_no in _HEADERLESS_MERGE_LAST_IS_CUMULATIVE_RCEPTS),
            ).items())
        elif cum_map is not None:
            # 2단[3개월|누적] 헤더 검출 표 — '누적' 토큰이 붙은 컬럼만 위치로 선택.
            pairs = [(off, amounts_by_pos[pos]) for pos, off in cum_map.items()
                     if pos < len(amounts_by_pos) and amounts_by_pos[pos] is not None]
        elif multicol_periods:
            # R389: a table that prints two cells per period (detail | subtotal). The main path
            # compacts the printed cells into periods for such tables; do the same here so the
            # EPS row lands in the same period columns as every other row of the table.
            pairs = list(enumerate(present[:multicol_periods]))
        else:
            # FY 또는 2단 헤더 미검출 — 앞 3개 **열 위치**(당기/전기/전전기).
            # ★R144(2026-09-19) — 예전엔 `present`(None 을 뺀 압축 리스트)를 썼다. 그러면
            #   당기 셀이 공란인 행에서 열이 통째로 왼쪽으로 밀려 **전기 값이 당기 값으로
            #   둔갑**한다(실측 확정: 삼성물산 20160330002954·20170331003913 연결IS
            #   '중단사업 주당이익' — 원문 당기=공란/전기=3,418/전전기=470 인데 DB 에
            #   당기=3,418, 전기=470 으로 저장). 공란은 공란으로 남긴다 — 짐작 금지(R0/R6).
            #   본류(`_emit_section_lines`)와 `cum_map` 분기는 이미 위치 기준이라 이 분기만
            #   같은 규약으로 맞춘 것이다.
            pairs = [(pos, amt) for pos, amt in enumerate(amounts_by_pos[:3])
                     if amt is not None]
        if not pairs:
            # 금액 없는 '주당' 행 = 그 표의 EPS 섹션 헤더. R144 에서는 여기서
            # `in_eps_section` 래치를 세웠으나, R145 에서 그 역할을 `section_paths`
            # (들여쓰기 스택)가 대신한다 — 스택은 래치가 아니라서 "총액 섹션이 EPS
            # 섹션보다 뒤에 오는 표"에서도 오판하지 않는다(R144 의 one-way latch 결함).
            continue
        # ★본류에서 빼도 안전한가 — 이 행이 EPS 라는 **양성 증거**가 있을 때만.
        #   (a) 표가 '주당' 라벨에 원(₩)을 명시 선언했거나, (b) 원문이 스스로 EPS 절
        #   안이라고 밝혔거나(`section_path`), (c) 라벨 구조가 EPS 라고 말하거나.
        #   증거 없이 빼면 NI귀속 오판 행의 **총액이 통째로 사라진다**(위 docstring).
        #   ★`D`(헤더 없는 표의 최상위 행)도 여기 포함해야 한다 — 빼면 본류가 같은 행을
        #     한 번 더 담아 ×10⁶ 유령행이 생긴다(R144 가 밟은 지뢰 그대로). 본류는
        #     `table_has_eps_header` 를 스스로 계산할 수 없어(`extract_rows` 가 EPS
        #     헤더를 드롭한다) `D` 가 꺼진 채 판정하므로, 이 집합이 유일한 다리다.
        if (eps_unit_declared or _in_eps_section(sec_path)
                or (report_fiscal_year >= _EPS_STRUCTURAL_RULE_MIN_FY
                    and (_EPS_METHOD_RE.search(strip_cell_whitespace(label))
                         or _EPS_PROFIT_RE.search(strip_cell_whitespace(label))
                         or _eps_headerless_toplevel(
                             sec_path, table_has_eps_header=table_has_eps_header,
                             prev_toplevel_label=anchor)))):
            emitted_labels.add(label.strip())
        for col_idx, amount in pairs:
            ctx_fy = report_fiscal_year - col_idx
            emit(ReportLineRow(
                corp_code=corp_code, rcept_no=rcept_no,
                report_fiscal_year=report_fiscal_year, report_fiscal_period=report_fiscal_period,
                statement=statement, basis=basis,
                # ★R145 — 예전엔 `"주당손익"` 고정 문자열이었다. 원문 조상 체인을 그대로
                #   담아 (a) "왜 EPS 로 봤는지"를 사후에 SQL 로 되물을 수 있게 하고,
                #   (b) 계층3 이 EPS 와 총액을 섹션으로 가를 수 있게 한다.
                section_path=sec_path,
                label_raw=label, col_index=col_idx, context_fiscal_year=ctx_fy,
                period_kind="duration", is_cumulative=(report_fiscal_period != "FY"),
                value_won=int(amount), value_exact=getattr(amount, "exact", None),
                adecimal=_adecimal_from_unit(unit), unit_source=eps_source,
                currency=eps_currency,
                source_ref=f"eps/{label[:70]}"[:180],
                context_raw=_synth_acontext(basis, "duration", col_idx, ctx_fy, statement),
                # EPS 는 표 본류 순회 밖(별도 패스)이라 행 위치를 주장하지 않는다 → node_role NULL.
                row_order=None, depth=None, node_role=None,
                table_seq=table_seq, table_title=table_title,
            ))
    return emitted_labels


def _is_fx_only_table(table, unit_of) -> bool:
    """True when the table's unit is undeclared in won and its declaration is a foreign currency only."""
    if unit_of.get(id(table)) is not None:
        return False
    decl = declaration_text(table) or inherited_declaration_text(table)
    return ColumnUnits.from_declaration(decl).kind == FX_ONLY


def _skip_as_2tier_duplicate(table, unit_of, two_tier_fx_kinds) -> bool:
    return _is_fx_only_table(table, unit_of) in two_tier_fx_kinds


def _emit_section_lines(
    section_code: str,
    tables_with_unit: list[tuple],
    *,
    emit,
    corp_code: str,
    rcept_no: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
    doc_default_unit: tuple = (None, None),
    section_unit_cache: dict | None = None,
) -> None:
    """한 섹션(BS_C 등)의 데이터 TABLE 들을 컬럼기반으로 읽어 report_lines 행 방출.

    text.py `_emit_section` 과 동일한 표 선택/컬럼 판독 로직(interim 누적컬럼 선택 포함) —
    canonical 매핑·귀속행 라우팅만 제거. 상세 판단 근거는 text.py 쪽 주석 참고(그대로 재사용).

    `doc_default_unit` — `text.py::document_default_unit()` 이 문서 전체에서 미리 찾아둔
    (multiplier, 근거원문). 그 표에 로컬 선언이 전혀 없을 때 최후 수단으로 쓴다.
    `section_unit_cache` — R67(2026-09-03): `doc_default_unit` 보다 **먼저** 시도하는
    `text.py::nearest_section_default_unit()` 용 문서-수명 캐시(dict, 호출측이 파일 하나당
    한 번 만들어 여러 섹션 호출에 공유). None 이면 이 호출 안에서만 쓰는 빈 dict로 대체.
    """
    if section_unit_cache is None:
        section_unit_cache = {}
    basis, period_kind = _SECTION_META[section_code]
    statement = section_code.split("_")[0]
    tables = [t for t, _, _ in tables_with_unit]
    unit_of = {id(t): u for t, u, _ in tables_with_unit}
    # ★ table_seq 는 **문서 순서**여야 한다. 아래 data_tables 는 표 크기순으로 정렬해 순회하므로
    #   (큰 표 우선 = 기존 표 선택 로직) enumerate 를 쓰면 안 된다. tables 가 문서 순서다.
    # ★같은 표 객체가 tables 에 두 번 담기는 경우가 있다(섹션 감지가 같은 TABLE 중복 수집).
    #   dict 인 doc_seq 는 마지막 인덱스로 덮이는데 아래 루프는 그 표를 **두 번 순회**해,
    #   같은 키(table_seq·row_order·col_index)에 **같은 값 행이 두 벌** 쌓였다 — 전수 실측
    #   report_lines 중복 키 1,076,974 그룹의 정체(2026-07-30). dict 는 삽입 순서를
    #   보존하므로 문서 순서를 유지한 채 중복만 제거한다.
    tables = list(dict.fromkeys(tables))
    doc_seq = {id(t): i for i, t in enumerate(tables)}
    interim_flow = statement in ("IS", "CF") and report_fiscal_period in ("H1", "Q1", "Q3")
    cum_maps = {id(t): (_interim_cumulative_cols(t) if interim_flow else None) for t in tables}
    has_2tier = interim_flow and any(v is not None for v in cum_maps.values())
    # R257 - the non-2-tier table is only a duplicate data source of the 2-tier one when both are in
    # the same currency class; a foreign-currency (USD) face statement printed beside the won one
    # (두산밥캣 20180515001448) is a different statement and must not be skipped.
    two_tier_fx_kinds = {_is_fx_only_table(t, unit_of) for t in tables if cum_maps[id(t)] is not None}
    data_tables = sorted(tables, key=lambda t: len(t.findall(".//TR")), reverse=True)

    for table in data_tables:
        cum_map = cum_maps[id(table)]
        if has_2tier and cum_map is None and _skip_as_2tier_duplicate(table, unit_of, two_tier_fx_kinds):
            continue  # 2단(3개월/누적) 표 존재 시 연간비교(비2단) 표는 스킵(중복 데이터원 배제)
        # R86(2026-09-09) — else 분기(선두 None 절삭)의 유일한 근거표 신호. extract_rows()가
        # 내부적으로 계산하는 것과 동일한 판정을 여기서도 한 번 더 구해둔다(RowData 는 이
        # 값을 외부로 안 돌려준다 — 아래 else 분기 참고).
        table_trs = table_direct_rows(table)
        table_has_note_column = (
            _table_has_comma_note_column([_get_cells(tr) for tr in table_trs])
            or _table_has_note_header(table_trs))
        unit = unit_of[id(table)]
        unit_source, currency, decl_raw = "declared", None, None
        # R132 — 예외목록에 있는 rcept 만, 선언된 배수가 있어도 강제로 덮어쓴다(자기모순
        # 단위선언 — 위 dict docstring 근거). 선언이 아예 없는(None) 일반 경로는 그대로
        # 아래 폴백을 탄다 — 이 override 는 "선언은 파싱됐지만 틀렸다"는 경우 전용.
        # R169 — 스캔으로 확정된 (rcept, section) 도 같은 자리에서 적용한다.
        override = _unit_override(rcept_no, section_code)
        if override is not None:
            unit, unit_source, decl_raw = override
        if unit is None:
            # ★ 원화 배수가 없다고 곧바로 버리지 않는다 — **표시통화가 외화**일 수 있다
            #   (실측 아남전자 008700: 2019+ 본문 8표 전부 '(단위 : USD)'). 그 경우 환산하지
            #   않고 표시통화 금액 그대로 담고, unit_source='fx_declared' 로 사실을 남긴다
            #   (사용자 결정 2026-08-05). 외화가 **원화와 섞인** 선언은 FX_ONLY 가 아니므로
            #   여기 오지 않는다 — 그런 표는 종전대로 열 판정을 따른다.
            decl = declaration_text(table) or inherited_declaration_text(table)
            cu = ColumnUnits.from_declaration(decl)
            if cu.kind == FX_ONLY:
                unit = cu.fx_mult
                unit_source, currency, decl_raw = SRC_FX, cu.currency, cu.raw_decl
            else:
                # R67(2026-09-03) — 같은 SECTION-2 폴백과 문서 전체 폴백("요약재무정보")
                # 둘 다 시도해, 배수가 더 작은(=덜 부풀리는) 쪽을 쓴다. "같은 섹션이라 더
                # 안전하다"는 가정이 항상 성립하지 않는다 — `_pick_fallback_unit` 참고.
                unit, decl_raw, unit_source = _pick_fallback_unit(
                    table, section_unit_cache, doc_default_unit)
                if unit is None:
                    logger.debug(f"[report_lines] 단위 미선언 → 스킵(보류): {rcept_no} {section_code}")
                    continue

        # R88(2026-09-09) — THEAD COLSPAN/ROWSPAN 그리드로 표 구조를 **먼저** 읽는다
        # (사용자 제안, 설계: docs/plans/report_lines_header_grid_column_map_design_
        # 2026-09-09.md). 성공하면 아래 cum_map/multicol/else 3갈래 추측(R85~R87이
        # 각자 다른 안전장치로 패치해온 바로 그 추측)을 전부 우회한다 — 실패(THEAD
        # 없음, 모르는 헤더 모양)하면 그 3갈래로 그대로 폴백(무변경, 회귀 위험 0).
        # SCE 는 열이 기간이 아니라 자본 구성요소 축이라 대상 아님(기존과 동일 제외).
        # R125 — 명세/소계 COLSPAN=2 중복 서브타입 열의 행별 유일값 해석은
        # report_fiscal_year>=2015 필링에만 연다(SB성보류 pre-2015 K-GAAP은 이 규칙이
        # 안 맞아 조용히 틀린 값을 냈던 실측 회귀 때문 — table_extractor.py
        # ::_columns_from_grid R125 docstring 참고).
        # R377 (2026-11-22) — the gate is widened from FY2015 to FY2014: FY2014 insurer/securities/
        # financial-holding quarter/half statements print the same [detail, subtotal] two-cell
        # period groups, and with the gate closed the grid read failed, so the position fallback
        # loaded the 3-month group (삼성생명 20141114001086: 6,641,942 instead of the printed
        # cumulative 20,337,364). Measured on all 7,007 FY2014 filings: 42 filings change, and
        # every spot-checked change moves the current-period cell to the printed cumulative cell.
        header_cols = parse_header_columns(
            table, allow_duplicate_subtype=(report_fiscal_year >= _DUPLICATE_SUBTYPE_MIN_FY),
        ) if statement in ("BS", "IS", "CF") else None
        header_cols = fold_spanned_header_columns(table, header_cols)   # R407
        # R118 —예외목록(rcept×statement×basis)에 있는 필링만 중복 라벨 열의 rank를
        # 교정한다(원문 자체의 헤더 오타, 위 함수 docstring 근거). R115 필터보다 먼저
        # 적용해야 그 필터가 교정된 rank 기준으로 안전하게 동작한다.
        header_cols = _apply_duplicate_period_label_fix(header_cols, rcept_no, statement, basis)
        # R115 — 분기/반기 보고서 표에 붙은 순수 연도서수(분기/반기 접미사 없는 "제N기")
        # 참고열은 이 보고서의 period_kind 와 다른 기간단위라 col_index 축에서 배제한다
        # (위 함수 docstring 근거). FY 보고서는 조기반환이라 무영향.
        header_cols = drop_mismatched_granularity_columns(header_cols, report_fiscal_period)
        # R228 — 기간 하나로 뭉친 헤더(데이터 열 ≥4): 제목표·헤더의 기간 토큰으로 나누거나(B),
        # 증거 없이 두 기간 구조면 이 표는 적재하지 않는다(A, 오염보다 결측).
        header_cols, span_verdict = resolve_collapsed_period_span(table, header_cols)
        if span_verdict == "skip":
            logger.debug(f"[report_lines] R228 기간 뭉친 헤더·증거 없음 → 표 보류: {rcept_no} {section_code}")
            continue
        header_cols = resolve_truncated_period_header(table, header_cols)   # R283

        if header_cols is not None:
            n_cols = max(c.position for c in header_cols) + 1
            table_rows = list(extract_rows(table, multiplier=unit, num_cols=n_cols,
                                            direct_only=True, skip_junk=False,
                                            keep_all_amount_cells=True,
                                            rcept_no=rcept_no))
        else:
            # 보험/증권 기간당 다열 포맷 감지(2단 누적표는 별도 경로라 제외).
            n_periods, multicol = (3, False) if cum_map is not None else _detect_period_layout(table)
            n_cols = max(cum_map) + 1 if cum_map else (8 if multicol else 3)

            # 표 전체 행을 먼저 materialize → 들여쓰기 stack 으로 section_path 부여(행 순서 필요).
            # preserve_col_positions: cum_map 표만 6-column 압축(선행 None pop-loop)을 끈다 —
            # 그 압축이 "당기3개월 disclosure 없음"(진짜 결측)과 "주석 컬럼이 비어서 생긴 선행
            # None"(_split_label_amounts 가 이미 위에서 제거 — 2026-08-24)을 구분 못 하고 뭉뚱그려
            # 당겨서 cum_map(절대위치 인덱싱)을 오정렬시켰다(Gate B 버그①, 코리안리/00104573/
            # 00172291 원문대조로 확정). 다른 두 소비 경로(multicol/else)는 이미 자체 재압축이라
            # 이 플래그를 안 보므로 결과가 그대로다(§1 실측).
            table_rows = list(extract_rows(table, multiplier=unit, num_cols=n_cols,
                                            direct_only=True, skip_junk=False,
                                            preserve_col_positions=(cum_map is not None),
                                            rcept_no=rcept_no))
        section_paths = _assign_section_paths(table_rows, statement)
        node_roles = _classify_positions(table_rows)
        table_seq = doc_seq[id(table)]
        # 표 제목 — 주석 표에 쓰던 것과 **같은 헬퍼**(직전 형제 텍스트 탐색). 신규 로직 아님.
        # 2표식이면 여기서 '연결손익계산서' / '연결포괄손익계산서' 가 각각 잡힌다.
        table_title = _note_heading(table)

        # ★R154 — 이 표가 스스로 "Q1 에서 3개월 = 누적"을 증명하는지 **표당 한 번**
        #   판정한다(행마다 다시 세지 않는다). 본류와 EPS 경로에 **같은 값**을 넘기는
        #   것이 핵심이다 — R144/R153 의 교훈("같은 판정을 두 경로가 각자 하면 갈린다").
        q1_cum_blank_use_3m = (
            report_fiscal_period == "Q1"
            and header_cols is not None
            and _q1_cumulative_proved_equal_to_three_month(header_cols, table_rows))

        # 주당손익(EPS)은 per-row 단위(원/주)라 표 본류에서 제외하고 아래 EPS 패스로 전사.
        eps_labels: set[str] = set()
        if statement == "IS":
            eps_labels = _emit_eps_lines(
                table, emit=emit, basis=basis, statement=statement,
                corp_code=corp_code, rcept_no=rcept_no,
                report_fiscal_year=report_fiscal_year,
                report_fiscal_period=report_fiscal_period,
                table_seq=table_seq, table_title=table_title,
                cum_map=cum_map, header_cols=header_cols,
                q1_cum_blank_use_3m=q1_cum_blank_use_3m,
                multicol_periods=_eps_multicol_periods(table, cum_map, header_cols))

        dual_closing_runs: dict[int, list] = {}   # R168 — per table
        for row in table_rows:
            if not row.account_name and not _te._R280_BLANK_LABEL_ROWS:
                continue
            # ★R144 — EPS 경로가 전사했고 그 표가 원(₩) 단위를 명시 선언한 행은 본류에서
            #   뺀다. 표가 백만원 선언이면 아래 기존 게이트가 그 행을 "EPS 아님"으로 보고
            #   **백만원 단위 유령 중복행**을 만들었다(`_emit_eps_lines` docstring 참고).
            #   기존 게이트에 **더하는** 조건이라 종전보다 빠지는 행이 늘지 않는다.
            if row.account_name.strip() in eps_labels:
                continue
            section_path = section_paths.get(id(row))
            # ★R145 — 예전엔 `"주당" in row.account_name` 부분문자열이었다. EPS 경로와
            #   **같은 판정 함수**를 쓴다(R144 교훈: 같은 판정을 두 경로가 각자 구현하면
            #   갈린다). 이 게이트가 좁아진 만큼 `지배주주당기순이익` 류 총액 행이 본류에
            #   남는다 — 그게 정답이다(설계문서 §3-2).
            #   ★`D` 는 여기서 **끈다**(`table_has_eps_header` 기본 True) — `table_rows`
            #     는 `extract_rows` 산출물이라 EPS 절 제목이 이미 드롭돼 "헤더 없음"을
            #     여기서 판정하면 항상 거짓이 된다. `D` 로 걸린 행은 위 EPS 경로가
            #     `eps_labels` 에 넣어주므로 바로 앞 스킵에서 걸러진다.
            if (_is_eps_label(row.account_name, section_path=section_path,
                              report_fiscal_year=report_fiscal_year)
                    and _looks_like_eps_amounts(row.amounts)):
                continue  # 진짜 EPS(원/주)만 본류에서 제외 — NI귀속 오판 가드(R27)
            def _select(amounts):
                # R160 (2026-10-12): the column choice below runs twice per row — once on the
                # parsed amounts and once with unreadable printed cells marked, see after.
                if header_cols is not None:
                    # R88 — 헤더 그리드로 확정된 위치→회계기간 맵으로 직접 선택(설계문서 §3-4).
                    # R113 — raw_amounts 를 같이 넘겨 순수 대시("-") 칸을 0으로 채택(원문
                    # 정책상 "-"=0, 결측 아님 — 위 select_by_header_columns 주석 참고).
                    # R116 — 예외목록에 있는 Q1 필링만 누적 공란 시 3개월 값을 대체 채택.
                    # R120 — 예외목록에 있는 필링만 무표지 2열 병합군에서 마지막 열(누적) 채택.
                    pairs = list(select_by_header_columns(
                        header_cols, amounts, raw_amounts=row.raw_amounts,
                        allow_three_month_as_cumulative=_q1_cum_fill_on(
                            report_fiscal_period, rcept_no, q1_cum_blank_use_3m),
                        zero_cumulative_is_blank=rcept_no in _Q1_CUM_PRINTED_ZERO_USE_3M_RCEPTS,
                        prefer_last_of_two_as_cumulative=(
                            rcept_no in _HEADERLESS_MERGE_LAST_IS_CUMULATIVE_RCEPTS),
                        closing_runs=dual_closing_runs,
                    ).items())
                elif cum_map is not None:
                    pairs = [(off, amounts[pos]) for pos, off in cum_map.items()
                             if pos < len(amounts) and amounts[pos] is not None]
                    if not pairs:
                        # ★2026-09-06(R74 후속, 트랙①) — 이 폴백은 "총계/귀속 요약행은 누적값
                        # 2개만 가져 누적컬럼(1,3) 위치가 비고 값이 0·2 등에 실린다"는 **진짜
                        # 결측** 전제로 설계됐다(위 §5.4류 사례). 그런데 cum_map 목표 칸의
                        # `raw_amounts`가 실제 숫자 텍스트인데 `amounts`만 None이면(=
                        # `_AMOUNT_SANE_MAX` 값-거부, R74와 같은 원인) 그 전제가 깨진다 — 실측
                        # 확정(00378363 3S FY2023 Q3 연결IS "매출액"): 당기누적(position1)·
                        # 전기누적(position3) 둘 다 자기모순 단위(×10⁶)로 거부됐는데, 이 폴백이
                        # "값이 있는 아무 칸"(전기 **3개월**, position2)을 주워 당기누적으로
                        # 둔갑시켰다 — 컬럼 밀림이 아니라 **완전히 다른 성격의 값**(3개월 vs
                        # 누적)이 뒤바뀌는, R74의 "else" 분기보다 위험한 변종. cum_map 목표 칸에
                        # 거부의 증거(진짜 숫자 텍스트)가 있으면 이 폴백 자체를 쓰지 않는다 —
                        # 결측으로 남기는 편이 엉뚱한 값보다 안전하다(R3 원칙).
                        raws = row.raw_amounts
                        targets_rejected = any(
                            pos < len(raws) and raws[pos].strip() not in _LABEL_REGION_PLACEHOLDERS
                            for pos in cum_map)
                        if not targets_rejected:
                            present = [a for a in amounts if a is not None]
                            pairs = list(enumerate(present))
                elif multicol:
                    # 기간당 다열: 비어있지 않은 금액을 압축 → [당기, 전기, 전전기] 로 매핑.
                    present = [a for a in amounts if a is not None]
                    # R376: a printed dash is a real cell. When the row's printed cells (amounts and
                    # dashes) are exactly one per period, keep the dash as its own (empty) period slot,
                    # else the next period's value is compacted into the current period.
                    raws_m = row.raw_amounts
                    slots = [a for i, a in enumerate(amounts)
                             if a is not None or (i < len(raws_m)
                                                  and raws_m[i].strip() in _PRINTED_DASHES)]
                    if len(slots) == n_periods and len(slots) != len(present):
                        pairs = list(enumerate(slots))
                    else:
                        pairs = list(enumerate(present[:n_periods]))
                else:
                    # ★2026-08-29(§5.4, classB 유형1) — text.py::_emit_section 의 동형 분기와
                    # 반드시 같이 고쳐야 하는 쌍둥이 로직. `acontext_missing[i]=True`(TE+ACODE
                    # 있고 ACONTEXT 없음 — DART 원문이 명시한 "이 기간 미공시")인 칸 앞에서는
                    # 절삭을 멈춰 진짜 결측으로 남긴다(원문이 실제로 그 기간을 안 비운 경우를
                    # 전기/전전기 값이 당기로 오귀속되는 것을 막는다). 신호 없는 칸(TD 등)은 기존
                    # 동작 그대로. 근거: docs/plans/gateb_trade_payables_classB_stale_column_
                    # investigation_2026-08-29.md §5~6.
                    # ★2026-09-06(R73 후속, 트랙①) — 두 번째 정지 신호 추가: `raw_amounts[i]`가
                    # 진짜 숫자 텍스트인데 `amounts[i]`가 None이면, 그 칸은 "원문이 비웠다"가
                    # 아니라 `parse_amount()`의 `_AMOUNT_SANE_MAX`(R3, 1경원 상한) 가드가 **값을
                    # 신뢰 못 해 거부**한 것이다(원문 단위선언이 실제 자릿수와 안 맞는 자기모순
                    # 필링 — declared "백만원"인데 본문이 이미 원 단위인 경우 등). 그런 칸을 진짜
                    # 공백과 똑같이 절삭하면, 거부된 값 뒤의 진짜 전기/전전기 값이 당기 열로
                    # 밀려 들어간다(실측 확정: 00204226 소프트센 FY2022 연결BS `이익잉여금(결손금)`
                    # — 당기 17,293,933,213원이 ×10⁶ 스케일에서 1경원 상한에 걸려 거부되고, 전기
                    # 6,570,137,526원이 그 자리로 밀려 당기 값으로 둔갑). 이 칸에서도 절삭을
                    # 멈춰 결측으로 남긴다 — "오염보다 결측을 택한다"는 R3 자신의 원칙을 이
                    # 압축 단계에도 그대로 잇는다. 근거:
                    # docs/plans/report_lines_sanemax_reject_compaction_shift_design_2026-09-06.md
                    # ★R86(2026-09-09) — 세 번째 정지 신호 추가: `table_has_note_column`(이 표에
                    # 주석참조 컬럼이 있다는 구조적 증거, R19/R65). classB(§5.1) 조사가 이미 밝힌
                    # 대로, 이 절삭 루프의 **유일한 정당한 존재 이유**는 "라벨 바로 다음 주석참조
                    # 칸이 빈 값으로 amount_cells 에 섞여 들어와 생기는 phantom 선두 None"(한화손해
                    # 보험류)이었고, 그 근본원인은 R19(2026-08-24)가 `_split_label_amounts_ex()`
                    # 단계에서 이미 제거했다 — 주석 컬럼이 있는 표에서만 여전히 필요할 수 있는
                    # 잔여 케이스에 대비해 그 표들(`table_has_note_column=True`)에서는 기존 동작을
                    # 그대로 둔다. 주석 컬럼이 **없는** 순수 기간열 표(`table_has_note_column=
                    # False`)에서 선두가 진짜 공백류(`raws[lead]`가 placeholder)라면, 그건 phantom
                    # 이 아니라 **원문이 실제로 그 기간을 비운 것**(K-GAAP→IFRS9 전환 등으로 특정
                    # 계정이 최근 기간엔 없고 오래된 기간에만 존재하는 경우 등) — 절삭하면 전기/
                    # 전전기 값이 당기 열로 둔갑한다(실측 확정: 삼성전자 20200330003851 2019FY 별도
                    # 현금흐름표 "장기매도가능금융자산의 처분/취득" 등 — 원문 [공란,공란,전전기값]
                    # 인데 절삭 후 전전기값이 당기로 저장됨). 이 표들에서도 절삭을 멈춰 결측으로
                    # 남긴다. 근거: docs/PARSING_RULES.md R86,
                    # docs/plans/gateb_trade_payables_classB_stale_column_investigation_2026-08-29.md §5.1.
                    amts = amounts
                    flags = row.acontext_missing
                    raws = row.raw_amounts
                    lead = 0
                    while (lead < len(amts) and amts[lead] is None
                           and not (lead < len(flags) and flags[lead])
                           and (lead >= len(raws) or raws[lead].strip() in _LEAD_TRIM_PLACEHOLDERS)
                           and table_has_note_column):
                        lead += 1
                    pairs = list(enumerate(amts[lead:]))
                return pairs

            pairs = _select(row.amounts)
            # R160 — an unresolved '.'-broken cell (`unresolved_dot_cell_indices`) is a printed
            #   value we cannot read: keep the row with a NULL value and the printed text in
            #   value_raw (R0-1 4항). Where it would sit is decided by the same column choice,
            #   run on a copy whose unreadable cells carry markers; only periods that got no
            #   value in the normal run are added, so no loaded number changes.
            marked, marks = _unreadable_markers(row)
            null_pairs = []
            if marks:
                have = {c for c, a in pairs if a is not None}
                null_pairs = [(c, marks[a]) for c, a in _select(marked)
                              if a in marks and c not in have]
            if header_cols is not None:
                # R168 — old [detail, balance] print layout: track the detail-cell run
                # so a group-closing row can be proved by arithmetic (see selector).
                update_dual_closing_runs(header_cols, row.amounts, dual_closing_runs)
            for col_idx, amount, raw in ([(c, a, None) for c, a in pairs]
                                         + [(c, None, t) for c, t in null_pairs]):
                if amount is None and raw is None:
                    continue
                emit(_row_to_line(
                    row=row, col_idx=col_idx, amount=amount, value_raw=raw,
                    basis=basis, period_kind=period_kind, statement=statement,
                    corp_code=corp_code, rcept_no=rcept_no,
                    report_fiscal_year=report_fiscal_year,
                    report_fiscal_period=report_fiscal_period,
                    unit=1 if _row_prints_won(row) else unit, section_code=section_code, section_path=section_path,
                    node_role=node_roles.get(id(row)),
                    table_seq=table_seq, table_title=table_title,
                    unit_source=unit_source, currency=currency, unit_decl_raw=decl_raw,
                ))


def _cell_span(td, attr: str) -> int:
    """COLSPAN/ROWSPAN 값(대소문자 혼용 대응). 없거나 파싱 불가면 1."""
    for k in (attr, attr.lower(), attr.capitalize()):
        if k in td.attrib:
            try:
                return max(1, int(td.attrib[k]))
            except (TypeError, ValueError):
                return 1
    return 1


# 라벨 영역 판정(LV′, 아래 `_build_col_labels`)에서 "금액이 아니어도 금액열 취급"할 placeholder.
# 원문에서 값이 없는 금액 열은 대시/공란으로 표기되는데, 그 열이 표본 행 전체에서 우연히
# 전부 이 표기이면 "금액 후보"로도 안 잡혀 라벨 영역이 과대해진다(T1.1 에서 반증된 첫 후보의
# 실패 원인) — 그래서 파싱 성공 **또는** 이 집합에 속하면 금액열로 카운트한다.
_LABEL_REGION_PLACEHOLDERS = frozenset(["", "-", "‐", "―", "–", "—", "ㅡ"])

# R248 — only a truly blank leading cell is a phantom (the note-reference slot mixed into the amount
# cells). A printed dash in an amount column is a real cell ("nothing in this period"): trimming it
# shifts the next period's value into the current column (안트로젠 20150513001760 CF).
_LEAD_TRIM_PLACEHOLDERS = frozenset([""])

# R376 - a printed dash (not a blank) in an amount column
_PRINTED_DASHES = _LABEL_REGION_PLACEHOLDERS - {""}


# R291 - a cell that prints two amounts, "5,805,822 (6,364,923)" (a foreign-currency amount and, in
# parentheses, its won equivalent). `parse_amount` and `_NUMBER_PATTERN` read neither, so a row whose
# only amounts are such cells was taken for a HEADER row (the header boundary is "the first row with a
# number-only cell") and its values were dropped. Deliberately narrow: a comma-grouped amount, then a
# parenthesised number - not "2016 2015" or "1,234 (주1)".
_PAIR_AMOUNT_CELL = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*\(-?[\d,]+(?:\.\d+)?\)$")


# R291-b (2026-12-25): a two-LINE cell whose first line is a (parenthesised) comma-grouped amount and whose second line is any
# printed number - '(21,660)\n91', '(61,689)\n11,010', '(1,163)\n1', '(4,264,792)\n(0)' (a row packing an asset and its grant).
# The cell is a pair amount like R291's: value not read, row and printed text kept. The break must be a real line break:
# '1,234 5' on one line stays outside (a footnote number may follow an amount).
_R291B_TWO_LINE_PAIR = True
_TWO_LINE_PAIR_AMOUNT_CELL = re.compile(
    r"^\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?[ \t]*\n[ \t]*\(?-?[\d,]*\d(?:\.\d+)?\)?$")


# The reader glues the lines of such a cell ('(21,660)91'): a PARENTHESISED comma-grouped amount that is closed and then followed
# directly by another number cannot be one number, so it is the same two-line pair.
_GLUED_PAIR_AMOUNT_CELL = re.compile(r"^\(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)\s*\(?-?[\d,]*\d(?:\.\d+)?\)?$")


# R444 (2026-12-25, user decision C): a note cell that mixes a comma-grouped amount with other printed text or numbers
# ('61,601원', '28,100,000 4매', '3.85 6,332,840 (RMB 40,000)', 'USD 49,900') and that no reader above turns into a value
# (R294/R427 first-line amount, R291 pair) is kept as a row with value_raw only - the print, no value. A cell with no
# comma-grouped amount (a bare '56.12%', '수준3', '1,124회' without grouping) stays out, as before.
_R444_MIXED_CELL = True
_R444_GROUPED = re.compile(r"(?<![\d,.])\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?(?![\d,])")
_R444_MAX_LEN = 80                      # a sentence is not a value cell
_R444_FX_MARK = re.compile(r"[A-Z]{3}|[$\uffe5\u20ac\xa3]")   # a currency code / mark: R370 note_fx_amounts already holds the foreign amount
_R444_MAX_HANGUL = 6                    # more Hangul than this is prose ('... 한도금액 USD 455백만이 포함되어 있습니다')


def is_mixed_amount_cell(text: str) -> bool:
    t = " ".join((text or "").split())
    if not (_R444_MIXED_CELL and t and len(t) <= _R444_MAX_LEN and _R444_GROUPED.search(t)):
        return False
    if _R444_FX_MARK.search(t) or len(re.findall(r"[\uac00-\ud7a3]", t)) > _R444_MAX_HANGUL:
        return False
    if _R444_GROUPED.fullmatch(t):
        return False                    # a lone amount is an ordinary value cell (unit rules decide), not a mixed one
    return split_amount_with_tail(text) is None and not is_pair_amount_cell(text)


# R502 (2026-12-31): an ungrouped number with only one of its brackets ('(188769', '(4490', '1234)') is the R241 cell
# without the thousands commas; no reader takes it, so the printed cell vanished (비나텍 20221114002210 '합 계',
# 대창 20171113000341 'DAECHANG AMERICA'). The row keeps its place, the print goes to value_raw, no value is read.
# At least 4 digits keeps footnote marks ('1)') out; a bare 4-digit year ('(2017', '2018)') is a date fragment.
_R502_UNBALANCED_UNGROUPED = True
_R502_RE = re.compile(r"^(?:[(\[]\s*[-−△▲]?\s*(\d{4,15})|[-−△▲]?\s*(\d{4,15})\s*[)\]])$")


def is_unbalanced_ungrouped_cell(text: str) -> bool:
    m = _R502_RE.match((text or "").strip()) if _R502_UNBALANCED_UNGROUPED else None
    if not m:
        return False
    digits = m.group(1) or m.group(2)
    return not (len(digits) == 4 and digits[:2] in ("19", "20"))


# R505 (2026-12-31): a number printed WITHOUT thousands commas that goes on over a line break ('37327\n6', '18438\n-'),
# carries a glued short bracket ('5557(6)': two printed lines) or has a space for a comma before a currency remark
# ('159 475 (INR 9,538)'). No reader takes it (no commas to prove where the number ends), so the cell and often the
# whole row vanished. The row keeps its place, the print goes to value_raw, no value is read (R6).
_R505_BROKEN_UNGROUPED = True
_R505_LINES_RE = re.compile(r"^[(\[]?\s*[-−△▲]?\s*(\d{4,15})\s*[)\]]?(?:[ \t]*\n\s*(?:[-－]|[(\[]?\d{1,15}[)\]]?))+$")
_R505_GLUED_RE = re.compile(r"^(\d{4,15})\(\d{1,3}\)$")
_R505_SPACED_RE = re.compile(r"^\(?\d{1,3} \d{3}\)?\s*\(\s*[A-Z]{3}\s*[\d,.]+\s*\)$")


def is_broken_ungrouped_cell(text: str) -> bool:
    t = (text or "").strip()
    if not (_R505_BROKEN_UNGROUPED and t):
        return False
    if _R505_SPACED_RE.match(t):
        return True
    m = _R505_LINES_RE.match(t) or _R505_GLUED_RE.match(t)
    if not m:
        return False
    d = m.group(1)
    return not (len(d) in (4, 6, 8) and d[:2] in ("19", "20"))     # a year or a date ('2017', '201712', '20171231')


# R449 (2026-12-26, user approved): a note cell that STARTS with an amount and goes on with print no reader above takes
# ('61,910,416USD 9,600,0000', '1,166.4원 (USD당 누적이익 ...)', '6,930원(단, ...)', '1316303 (596615)') used to vanish with
# its row. R444 leaves these out because of the currency mark or the long remark. The row is kept, the print goes to
# value_raw, no value is read. A lone foreign amount ('111,583,264,388(VND)', 'USD 1,000') stays out, as R444 decided.
_R449_AMOUNT_FIRST_CELL = True
_R449_CCY = r"(?:[A-Z]{3}|US\$|[$＄￥¥€£])"
_R449_AMOUNT = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?(?![\d,.])")
_R449_UNGROUPED = re.compile(
    r"^(?:\(?-?\d{4,}\)?\s*\(-?\d{4,}\)"                                                        # '1316303 (596615)'
    r"|\(?-?(?:\d{5,}|\d{1,3}\s,\d{3})\)?\s*\(?\s*" + _R449_CCY + r"\s*\(?[\d,.]+\)?)$")        # '1609768USD 12,760,000'
_R449_FOREIGN_ONLY = re.compile(r"^\(?-?[\d,.]+\)?\s*(?:백만|천|억|만)?\s*\(?\s*" + _R449_CCY + r"\s*[A-Z]?\s*\)?$")


def is_amount_first_cell(text: str) -> bool:
    t = " ".join((text or "").split())
    if not (_R449_AMOUNT_FIRST_CELL and t) or _R449_FOREIGN_ONLY.match(t):
        return False
    if _R449_UNGROUPED.match(t):
        return split_amount_with_tail(text) is None
    m = _R449_AMOUNT.match(t)
    return bool(m) and m.end() < len(t) and split_amount_with_tail(text) is None


def is_pair_amount_cell(text: str) -> bool:
    if (_R291B_TWO_LINE_PAIR and (_TWO_LINE_PAIR_AMOUNT_CELL.match((text or "").strip())
                                  or _GLUED_PAIR_AMOUNT_CELL.match(" ".join((text or "").split())))
            and split_amount_with_tail(text) is None):      # a cell R427/R294 already reads (first-line amount) keeps its value
        return True
    return bool(_PAIR_AMOUNT_CELL.match(" ".join((text or "").split())))


# R294 (2026-10-29): a cell whose FIRST line is a comma-grouped amount and whose following lines hold
# only a currency mark, a dash run or '<currency code> <amount>' ('171,750,000&cr; USD 44,000,000',
# '84,350,000 &cr;$', '34,000,000 &cr;-'). parse_amount returns None for the whole cell; the first line
# is the printed won amount. Anything else in the tail (Korean text, a note reference, another bare
# number) is refused - nothing is guessed (R6).
_CCY = r"[A-Z]{2,4}"                      # R294-b: any 2-4 capital letter code (DEM, RMB, RS, MMK ...)
_TAIL_AMT = r"-?(?:\d{1,3}(?:,\d{3})+|\d{3,})(?:\.\d+)?"   # grouped or 3+ digits: "NO 5" is not an amount
# R294-d: a well-known ISO code may be followed by a short amount ('USD 5,548 EUR 41'), and the yen /
# euro / pound marks are currency marks like '$' ('(￥179,312,180) ($4,294,383.44)')
_KNOWN_CCY = r"(?:USD|EUR|JPY|CNY|GBP|AUD|CAD|CHF|HKD|SGD|VND|KRW|RMB|THB|IDR|INR|MYR|PHP|TWD)"
_TAIL_FIRST = re.compile(r"^(\(?-?\d{1,3}(?:,\d{3})+\)?)(?![\d,.])")
# R294-e: a parenthesised foreign amount that carries a scale word - '(USD 325,000백만)', '(US$50,000천)',
# '(SGD 140백만)'. Only a currency mark + number + {천,백만,억,만} is accepted; a '포함' remark ('(US$ 5,717,069
# 포함)', refused on purpose by R294-d) and any other Korean text ('(중소기업은행)', '주') stay refused.
# R294-f: with a scale word the foreign amount may be 1-2 digits ('(USD 70백만)', '(USD 20백만)'): the word
# makes it an amount, which the bare-number guard above ("NO 5") cannot do without one.
_TAIL_FX_AMT = r"(?:" + _TAIL_AMT + r"\s*(?:천|백만|억|만)?|\d{1,2}(?:\.\d+)?\s*(?:천|백만|억|만))"
# R294-h: the currency mark may sit between the code and the amount ('(EUR?350,000천)', '(EUR€350,000천)': the euro sign
# was printed as '?'), and 'US $' may carry a space ('(US $ 1,000천)').
_TAIL_FX_SCALED = (r"\(\s*(?:US\s?[D$＄]|(?:US|U|JP)?[$＄￥¥€£]|" + _CCY + r")\s*[?$＄￥¥€£]?\s*" + _TAIL_FX_AMT +
                   r"\s*\)")
# R294-g (2026-12-12, user decision to extend R294): the tail may also be a unit word printed right after the amount
# ('93,916 주', '35,992,704주', '19,500원'), a footnote reference ('52,478 (주4)', '(*1)') or a parenthesised remark
# with no digit in it ('9,400,000,000 (후순위)', '5,880,000&cr;(중소기업은행)'). The first-line amount is the printed
# value (R0-2), the whole print stays in value_raw. A remark with a digit ('(기존: 2,500원)', '(USD 47,625 포함)')
# stays refused, and a unit word of its own ('주', '좌', '원') is not scaled by the table multiplier.
_TAIL_G = (r"|(?<![가-힣])(?:주|좌|원)(?![가-힣])"
           r"|\(\s*(?:주\s*\d{1,2}|\*+\s*\d{0,2})\s*\)"
           r"|\(\s*(?=[^()\d]*[가-힣])[^()\d]{1,60}\)")
_TAIL_OWN_UNIT = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})+\)?\s*(?:주|좌|원)(?![가-힣])")


def tail_has_own_unit(text: str) -> bool:
    """R294-g - the cell prints a count/won unit word right after its first amount, so the table multiplier does not apply."""
    return bool(_TAIL_OWN_UNIT.match(" ".join((text or "").replace("&cr;", " ").split())))


# R294-i: a currency-mark amount may be zero, a dash or have decimals ('(￥0) ($4,000,000.00)', '(￥174,000,000) ($-)',
# 'USD 0.00'); a lost-symbol '?' needs a real amount ('(?18,022)', '? 4,000,000').
# R294-j: a currency code + amount may carry a scale word outside parentheses ('USD 1,430천 JPY 1,130백만') and a lone
# '/' may separate foreign amounts ('USD 2,400,000 / USD 3,400,000'). A bare number after the tail stays refused.
_TAIL_MARK_AMT = r"(?:" + _TAIL_AMT + r"|0(?:\.0+)?(?![\d,.])|[-－])"       # a short non-zero '$5' stays refused (R294-c)
# R294-k (2026-12-17, user decision A): a parenthesised foreign amount may carry the printed remark words '포함',
# '한도지급보증 포함' and the region prefix '미주,' ('(USD 47,500포함)', '(USD 2,394,000 한도지급보증 포함)',
# '(미주,USD 5,000,000)'). Only these words; any other Korean text ('(중소기업은행)', 'USD 300,000 담보') stays refused.
_TAIL_FX_ONE = (r"(?:US\s?[D$＄]|(?:US|U|JP)?[$＄￥¥€£]|" + _CCY + r")\s*[?$＄￥¥€£]?\s*" + _TAIL_FX_AMT)
_TAIL_FX_REMARK = (r"\(\s*(?:미주\s*,\s*)?" + _TAIL_FX_ONE + r"\s*(?:한도지급보증\s*)?(?:포함)?\s*\)")
_TAIL_ITEM = (r"(?:" + _TAIL_FX_SCALED + r"|" + _TAIL_FX_REMARK + r"|\(?(?:(?:US|U)?[$＄￥¥€£]\s*" + _TAIL_MARK_AMT + r"|\?\s*" + _TAIL_AMT +
              r"|" + _KNOWN_CCY + r"\s*\d{1,2}(?:\.\d+)?(?![\d,.])"
              r"|" + _CCY + r"\s*(?:" + _TAIL_FX_AMT + r"|[-－]))\)?"
              r"|USD|US\$|[$＄￦U]|[-－=]+|/" + _TAIL_G + r")")
_R427_FIRST_LINE_AMOUNT = True                      # R427: see parser/xml/dart_xml_parser.py
_R427B_WON_SUFFIX = True                             # R427-b: the first line may carry its own '원'
_R427C_SPAN_AND_COUNT = True                         # R427-c: the only later line may be a small count with a unit ('4매')
_R427C_COUNT_LINE = re.compile(r"\s*\d{1,3}\s*[매주좌]\s*")
_R427D_MULTI_COUNT_TAIL = True                       # R427-d: several count lines ('4매\n2대'); the reader may have dropped later line breaks
_R427D_COUNT_LINES = re.compile(r"(?:\s*\d{1,3}\s*[매주좌대])+\s*")
_TAIL_REST = re.compile(r"^(?:\s*" + _TAIL_ITEM + r")+$")


def split_amount_with_tail(text: str) -> str | None:
    """R294 - the first-line amount of an 'amount + foreign/symbol tail' cell, else None.
    The grid hands over the cell with its line breaks folded into a space or dropped altogether
    ('160,500,000USD 8,000,000'), so the tail is matched as a token sequence, not as lines."""
    t = " ".join((text or "").replace("&cr;", " ").split())
    m = _TAIL_FIRST.match(t)
    if not m:
        return None
    if _TAIL_REST.match(t[m.end():]):
        return m.group(1)
    # R427 (user decision A): a cell stacked over several lines whose first line is exactly one grouped amount - the
    # first line is the printed amount, the later lines (other amounts, remarks) are not stored.
    first_line = (text or "").lstrip().split("\n", 1)
    if (_R427_FIRST_LINE_AMOUNT and len(first_line) == 2 and first_line[1].strip()
            and (re.search(r"\d{1,3}(?:,\d{3})+|\d{4,}", first_line[1])      # a later line prints another amount
                 or (_R427C_SPAN_AND_COUNT and (_R427C_COUNT_LINE.fullmatch(first_line[1])
                                           or (_R427D_MULTI_COUNT_TAIL and _R427D_COUNT_LINES.fullmatch(first_line[1])))))):   # R427-c: or a count with a unit
        fl = first_line[0].strip()
        fm = _TAIL_FIRST.match(fl)
        # R427-b: the first line may end with its own '원' ('42,800원'); R294-g (`tail_has_own_unit`) then keeps the table unit off it
        if fm and (fm.end() == len(fl) or (_R427B_WON_SUFFIX and fl[fm.end():] == "원")):
            return fm.group(1)
    return None


# R296 - the reader (parser/xml/dart_xml_parser.py::_mark_stacked_rows) marks each in-cell line break of a
# row that packs several logical rows into its cells with U+E001. A cell of such a row is a number cell
# for the header boundary / label-area width when one of its lines is an amount, and the row is split
# line by line (label line j <-> line j of every value cell).
_STACK = "\ue001"
_R304_TWO_LINES = True                           # R304: see parser/xml/dart_xml_parser.py


def is_stacked_amount_cell(text: str) -> bool:
    return _STACK in (text or "") and any(parse_amount(x.strip(), 1) is not None for x in text.split(_STACK))


def _stacked_subrows(label: str, value_cells, offset: int):
    """R296 - [(sub_label, {col_idx: line_text})] for a row whose label cell and every printed value cell
    carry the same number of marked lines, else None (the caller then keeps the cells as they are).
    A sub-label is its line; a line indented deeper than an earlier line is prefixed with that line
    ('수익>금융수익', '수익>소계'), like the '>' join of multi-level labels."""
    lines = label.split(_STACK)
    k = len(lines)
    if k < (2 if _R304_TWO_LINES else 3):
        return None
    cols: dict[int, list[str]] = {}
    merged = 0                                             # R509: cells left unmarked by the reader
    for c in value_cells:
        if not c.text.strip():
            continue
        ls = c.text.split(_STACK)
        if ((k == 2 and _R304_TWO_LINES) or _R493_LONE_DASH_TALL_STACK) and c.text.strip() == "-":
            continue                                       # R304 / R493: a lone dash prints no amount
        if len(ls) != k:
            if _R509_ONE_AMOUNT_COLUMN and k >= 3 and len(ls) == 1:
                merged += 1                                # R509: one print for the whole group, stays on the base row
                continue
            return None
        cols[c.grid_col - offset] = [x.strip() for x in ls]
    if not cols or (merged and len(cols) != 1):
        return None
    out, stack = [], []                                    # stack: [(indent, text)]
    for j, raw_line in enumerate(lines):
        text = raw_line.strip()
        if not text:
            continue
        indent = len(raw_line) - len(raw_line.lstrip())
        if merged:       # R509: the names are one parallel list, a leading space after the line break is not a level
            out.append((text, {ci: v[j] for ci, v in cols.items()}))
            continue
        if k == 2 and j == 1 and text.startswith("(") and stack:
            indent = stack[-1][0] + 1                      # R304: '(국고보조금)' qualifies the line above
        while stack and stack[-1][0] >= indent:
            stack.pop()
        out.append((">".join([t for _, t in stack] + [text]), {ci: v[j] for ci, v in cols.items()}))
        stack.append((indent, text))
    return out


_R296C_STACKED_VALUE_CELLS = True                # R296-c: see parser/xml/dart_xml_parser.py
_R509_ONE_AMOUNT_COLUMN = True                   # R509: see parser/xml/dart_xml_parser.py
_R493_LONE_DASH_TALL_STACK = True                # R493: see parser/xml/dart_xml_parser.py


def _stacked_value_subrows(label: str, value_cells, offset: int, label_cells=()):
    """R296-c - ([base_cells], [(sub_label, {col_idx: line_text})]) for a row with a ONE-line first cell whose stacked
    cells (marked lines) all carry the same number of lines: the first stacked cell is a name column (its line j
    extends the label: 'parent>name j'; it may sit in the label area), each later stacked cell prints value j.
    Cells that are not stacked stay on one base row without the stacked cells. None when the row is not of this shape."""
    st = sorted([c for c in list(label_cells) + list(value_cells) if _STACK in c.text], key=lambda c: c.grid_col)
    if len(st) < 2:
        return None
    parts = [c.text.split(_STACK) for c in st]
    k = len(parts[0])
    if k < 2 or any(len(p) != k for p in parts):
        return None
    names = [x.strip() for x in parts[0]]
    if any(parse_amount(x, 1) is not None for x in names):
        return None
    if any(c.grid_col < offset for c in st[1:]):
        return None                                          # only the name cell may sit in the label area
    in_label = st[0].grid_col < offset
    subs = []
    for j in range(k):
        if not names[j]:
            continue
        cols = {c.grid_col - offset: parts[n + 1][j].strip() for n, c in enumerate(st[1:]) if parts[n + 1][j].strip()}
        if cols:
            if in_label:
                lab = ">".join([c.text.strip() if c is not st[0] else names[j] for c in label_cells if c.text.strip()])
            else:
                lab = f"{label.strip()}>{names[j]}"
            subs.append((lab, cols))
    base = [c for c in value_cells if _STACK not in c.text]
    return base, subs


# R418: a header block can continue past a row that prints only dashes ('액면이자율 | - | - | -', a printed row with no
# amount) when the row right below it is the period header of the value columns ('| 당반기말 | 전기말 | 당반기말 | ...'). The
# dash row has no amount, so the first-amount-row test ended the header there and the period row fell into the body: the
# value columns then had no period word in their path and the prior-period (전기말) values were stored as current.
_R418_DASH_ROW_THEN_PERIOD_HEADER = True
_DASH_CELL = re.compile(r"^[-\u2013\u2014]+$")
_PERIOD_WORD_CELL = re.compile(r"^(?:당|전)(?:분|반)?기(?:말|초)?$")


def _physical_texts(row) -> list[str]:
    return [" ".join(c.text.split()) for c in row if not c.inherited]


def _is_dash_only_row(row) -> bool:
    """First cell is the row label; every other non-empty physical cell is only dashes (at least one)."""
    cells = [t for t in _physical_texts(row)[1:] if t]
    return bool(cells) and all(_DASH_CELL.match(t) for t in cells)


def _is_period_word_row(row) -> bool:
    """Every non-empty physical cell after the first is a bare period word (at least two of them); the first cell is the
    corner of the header (empty, or a corner word such as '구분') and prints no amount."""
    texts = _physical_texts(row)
    cells = [t.replace(" ", "") for t in texts[1:] if t]
    return len(cells) >= 2 and all(_PERIOD_WORD_CELL.match(t) for t in cells) and not _NUMBER_PATTERN.search(texts[0])


_R443_HEADERLESS_FIRST_DATA_ROW = True   # R443
_GROUPED_AMOUNT_CELL = re.compile(r"\(?-?\d{1,3}(?:,\d{3})+\)?")


def _row_is_labelled_amount_row(row) -> bool:
    """R443 - a grid row that starts with text label cell(s) (a footnote marker cell such as '(*)' may come first)
    and then prints two or more comma-grouped amounts is a data row, never a header row (a year header prints
    '2014'/'2013' without a comma). The label cells are the cells before the first comma-grouped amount."""
    physical = [" ".join(c.text.split()) for c in row if not c.inherited]
    first_amount = next((i for i, t in enumerate(physical) if _GROUPED_AMOUNT_CELL.fullmatch(t)), None)
    if first_amount is None or first_amount == 0:
        return False
    if not re.search(r"[가-힣A-Za-z]", " ".join(physical[:first_amount])):
        return False
    return sum(1 for t in physical[first_amount:] if _GROUPED_AMOUNT_CELL.fullmatch(t)) >= 2


# R499 (2026-12-31, notes only): a cell that prints nothing but foreign amounts ('$6,868,594', 'USD2,000,000USD3,000,000',
# '(EUR 1,200천)', '2,000,000USD') is an amount cell for the header boundary. No reader above takes it (note_lines keeps
# won amounts only, R370), so leading rows of such cells were read as header rows: their print became part of the column
# labels and their foreign amounts never reached note_fx_amounts.
_R499_FOREIGN_CELL_ENDS_HEADER = True
_R499_MORE_CCY = (r"(?:CNH|PKR|NZD|SEK|NOK|DKK|MXN|BRL|PLN|CZK|HUF|RUB|TRY|KZT|AED|SAR|KWD|QAR|MMK|BDT|LKR|EGP|ZAR|CLP|PEN|COP|ARS"
                  r"|UAH|UZS|KHR|LAK|MNT|DEM|DM|RM)")
_R499_CCY = r"(?:US\s?[$＄]|[$＄￥¥€£]|" + _KNOWN_CCY + r"|" + _R499_MORE_CCY + r")"
_R499_NUM = r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,.])\s*(?:천|백만|억|만)?"
_R499_ITEM = r"\(?\s*(?:" + _R499_CCY + r"\s*\(?\s*" + _R499_NUM + r"|" + _R499_NUM + r"\s*\(?\s*" + _R499_CCY + r")\s*\)?\s*\)?"
_R499_FOREIGN_CELL = re.compile(r"^" + _R499_ITEM + r"(?:\s*[,/]?\s*" + _R499_ITEM + r")*$")


def is_foreign_amount_cell(text: str) -> bool:
    t = " ".join((text or "").replace("&cr;", " ").replace(_STACK, " ").split())
    return bool(t) and len(t) <= 200 and _R499_FOREIGN_CELL.match(t) is not None


# R533 (2027-01-02, notes only): the same cell may print a little more than the amounts: a spelled unit ('USD 24,000천미불'), a
# footnote mark ('USD 2,500,000(*)'), the side of a forward ('USD 1,200,000 / 매도'), won amounts beside the foreign one
# ('41,022(USD 37,320)105,000'), a misplaced comma ('USD 2,500,000,00'). Nothing else may be left: a cell that prints a name
# ('FRN 외화사채 USD10,000,000'), a pair ('USD 1,968 (USD/KRW)') or a sentence may title a column. Only the header boundary uses it.
_R533_FOREIGN_CELL_WITH_TAIL = True
_R533_NUM = r"-?\d{1,3}(?:,\d{3})+(?:[,.]\d+)*(?![\d])"
_R533_CCY = r"(?:" + _R499_CCY + r"|OMR)"
_R533_ITEM = re.compile(r"(?:(?<![A-Za-z])" + _R533_CCY + r"\s*\(?\s*" + _R533_NUM + r"|" + _R533_NUM
                        + r"\s*(?:천|백만|억|만)?\s*\(?\s*" + _R533_CCY + r"(?![A-Za-z]))")
_R533_REST = re.compile(                     # '621(EUR 485,629)': a won amount below 1,000 stands before the bracket
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?=\s*\()|약|(?:천|백만|억|만)?\s*(?:미?달러|미?불|유로|엔화?|위안화?|원)|천|백만|억|만|상당액?|매수|매도"
    r"|\(\s*(?:\*+\s*\d*|주\s*\d*)\s*\)|\*+\d*|[\s()\[\],/+:?-])*")


def is_foreign_amount_with_tail_cell(text: str) -> bool:
    t = " ".join((text or "").replace("&cr;", " ").replace(_STACK, " ").split())
    if not t or len(t) > 200 or not _R533_ITEM.search(t):
        return False
    return _R533_REST.fullmatch(_R533_ITEM.sub(" ", t)) is not None


# R507 (notes only): an amount column whose first body cell is foreign ('$480,000') and whose other amounts sit on
# ROWSPAN continuation rows ('1,200,000' is then the row's first physical cell) is never counted by LV', so it is taken
# as part of the label region and the printed amounts are stored as row labels.
_R507_CONTINUATION_AMOUNT_COLUMN = True
# R510 (notes only): an amount printed with dots for thousands ('1.600.000') is not read as a number (R446), so a
# column whose only figures look like that was taken as part of the label region and the print became the row name.
_R510_MULTI_DOT_AMOUNT_COLUMN = True


def _continuation_amount_column(body_rows, offset: int) -> int | None:
    """R507 - the leftmost column (>0, left of `offset`) that is printed as the first physical cell of a ROWSPAN
    continuation row as a comma-grouped amount and holds nothing but amounts or dashes in the whole body."""
    for col in range(1, offset):
        cells = [(k, c.text.strip()) for row in body_rows
                 for k, c in enumerate([x for x in row if not x.inherited]) if c.grid_col == col and c.text.strip()]
        if not any(k == 0 and _GROUPED_AMOUNT_CELL.fullmatch(t) for k, t in cells):
            continue
        if all(_GROUPED_AMOUNT_CELL.fullmatch(t) or _DASH_CELL.match(t) or is_foreign_amount_cell(t)
               for _, t in cells):
            return col
    return None


# R525 (2027-01-01): dash line(s) above an amount line ('-\n\n464,121') carry no value (R296-b / R301: which line is the
# cell's value is not printed), but the row is a data row: as the only amount of the first row it was read as header and the
# printed row vanished (20151113001218 table 8 '통화선도자산 / 통화선도부채').
_R525_DASH_LINES_END_HEADER = True
_R525_DASH_LINES_CELL = re.compile(r"\s*(?:-[ \t]*\n\s*)+\d{1,3}(?:,\d{3})+\s*")


# R527-b (2027-01-01): a cell that prints two or more grouped amounts and nothing else, on lines of their own or side by
# side ('29,000,000\n25,200,000', '12,000,000  6,240,000  3,600,000'), is no column title.
# The header test folds the lines into one text, and `is_pair_amount_cell` refuses the cell because R427 reads its first
# line, so a first data row whose only amounts are such cells was read as header and vanished (20180515002077 table 24).
# Where the boundary lies is all this decides; the cell is read as before.
_R527B_STACKED_AMOUNTS_END_HEADER = True
_R527B_STACKED_AMOUNTS = re.compile(r"\s*\(?-?\d{1,3}(?:,\d{3})+\)?(?:\s+\(?-?\d{1,3}(?:,\d{3})+\)?)+\s*")


# R528 (2027-01-01): such a cell may also hold lines that print a short number or a dash ('978,832\n22\n7,524',
# 20190515002204 table 63), and the reader drops the line break after a closing bracket ('(180,933)10,293,442',
# 20200515001046 table 22). Two grouped amounts are still required. A lone dash counts only on a line of its own:
# '1,000 - 2,000' may be the title of a range column.
_R528_SHORT_LINES_END_HEADER = True
_R528_LINE = re.compile(r"(?:(?:\(-?\d{1,3}(?:,\d{3})+\)\s*|-?\d{1,3}(?:,\d{3})+(?=\s|\(|-{2}|$)\s*|-{2,}\s*)+|\(?-?\d{1,3}\)?|-)")
_R528_GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+")


def _is_stacked_number_lines(text: str) -> bool:
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    return len(_R528_GROUPED.findall(text or "")) >= 2 and all(_R528_LINE.fullmatch(ln) for ln in lines)


def _grid_header_split(table, *, use_header_span: bool = False, note: bool = False):
    """`expand_table_grid`로 표를 펼치고 헤더 구간(n_header)·라벨 영역 폭(offset=LV′)·
    헤더 그리드 폭(width)을 계산한다 — **한 곳에서만** 한다.

    ★왜 공용 함수인가(T1.3 반드시 지킬 전제) — 헤더 라벨 사전(`_build_col_labels`)과 본문
    행 산출(`_emit_note_lines`)이 서로 **다른 offset 계산**을 쓰면 `col_label.get(col_idx)`
    조회가 어긋난다. 두 곳이 각자 다시 계산하게 두면 알고리즘이 미묘하게 갈릴 위험이 있어
    (예: whitespace 정규화를 한쪽만 빼먹는 식) 계산 자체를 여기 하나로 묶는다.

    Returns:
        `(grid_rows, n_header, offset, width)` — 판정 불가(헤더/본문 경계 못 찾음·표가
        비어 있음)면 `(grid_rows_or_[], None, None, None)`. `grid_rows`는 판정 실패해도
        (호출자가 원하면) 그대로 돌려준다 — 표 자체는 파싱됐을 수 있어서다.
    """
    grid_rows = expand_table_grid(table)
    if not grid_rows:
        return grid_rows, None, None, None

    # 헤더 구간 = 첫 데이터 행 전까지. 판정 텍스트는 이 행의 **물리적** 셀만 본다(상속 칸은
    # 원문에 없는 칸이라 이 판정에 넣지 않는다) — whitespace 접기는 구 버전과 동일하게
    # 유지한다(멀티라인 헤더 셀 대응, `_NUMBER_PATTERN`이 앵커드 패턴이라 접지 않으면
    # 내부개행이 있는 셀에서 판정이 갈린다).
    n_header = 0
    for row in grid_rows:
        physical_texts = [" ".join(c.text.split()) for c in row if not c.inherited]
        # R442: a split amount ('2,442,38 0') is an amount too - else the first data row is read as header
        physical_raw = [c.text for c in row if not c.inherited]      # R291-b: the line break is needed
        if len(physical_texts) > 1 and any(is_pair_amount_cell(t) for t in physical_raw[1:] if _R291B_TWO_LINE_PAIR):
            break
        if any(is_space_grouped_amount(t) for t in physical_raw[1:]):      # R524: '300 000' is an amount
            break
        if note and _R525_DASH_LINES_END_HEADER and any(_R525_DASH_LINES_CELL.fullmatch(t) for t in physical_raw[1:]):
            break                                                          # R525: '-\n464,121' prints an amount
        if note and _R527B_STACKED_AMOUNTS_END_HEADER and any(_R527B_STACKED_AMOUNTS.fullmatch(t) for t in physical_raw[1:]):
            break                                                          # R527-b: '29,000,000\n25,200,000'
        if note and _R527B_STACKED_AMOUNTS_END_HEADER and _R528_SHORT_LINES_END_HEADER and any(_is_stacked_number_lines(t) for t in physical_raw[1:]):
            break                                                          # R528: '978,832\n22\n7,524'
        if len(physical_texts) > 1 and any(_NUMBER_PATTERN.search(t) or _PAIR_AMOUNT_CELL.match(t)
                                           or split_amount_with_tail(t) is not None or is_stacked_amount_cell(t)
                                           or is_split_grouped_amount(t)
                                           for t in physical_texts[1:]):
            break
        n_header += 1
    if _R418_DASH_ROW_THEN_PERIOD_HEADER and 0 < n_header < len(grid_rows) - 1 \
            and _is_dash_only_row(grid_rows[n_header]) and _is_period_word_row(grid_rows[n_header + 1]):
        n_header += 2        # R418: '액면이자율 | - | - | -' then '| 당반기말 | 전기말 | ...' is still the header
    # R443: a headerless table (a continuation printed without THEAD) starts straight with a data row
    # ('취득원가 | 60,784,488 | 27,605,579 | ...'): a text label + two or more comma-grouped amounts. The forced
    # one-row header below would swallow it (its amounts become column labels, the row is not loaded).
    _r443_first_row_is_data = (
        _R443_HEADERLESS_FIRST_DATA_ROW and n_header == 0 and len(grid_rows) > 1
        and _row_is_labelled_amount_row(grid_rows[0]))
    if (n_header == 0 or n_header >= len(grid_rows)) and len(grid_rows) > 1 and not _r443_first_row_is_data:
        # ★2026-08-08(T3.6 회귀 수정): 판정 실패의 두 형태를 전부 헤더=1행으로 강제 폴백한다.
        #   ①n_header==0 — 첫 행 자체가 "숫자처럼" 보여 즉시 break(예: 헤더 셀이 연도 "2020"
        #     하나뿐 — _NUMBER_PATTERN 은 콤마 없는 4자리 숫자도 맞다고 본다).
        #   ②n_header>=len(grid_rows) — 끝까지 한 번도 안 깨져 전부 헤더처럼 보임(예: 데이터
        #     행이 죄다 음수인데 "-1,339"처럼 **선행 마이너스**라 `_NUMBER_PATTERN`이 숫자로
        #     못 잡음 — 괄호식 "(1,339)"만 인식). 실측(잔여, `census_note_header_none_
        #     fallback.py` 수정후 재실행) 775건/15,070,642표.
        #   DART 표는 관례상 데이터 앞에 헤더 행이 최소 하나 있다(`_table_has_data_rows`
        #   게이트를 통과했다는 것 자체가 진짜 데이터 표란 뜻이지, 첫 행부터 데이터란 뜻이
        #   아니다) — 두 경우 다 첫 행을 데이터로 오인하는 것보다 헤더로 강제 취급하는 쪽이
        #   훨씬 안전하다. 이 보정이 없으면 호출부가 offset=0 폴백으로 빠져 라벨 열 폭을
        #   반영 못 해 값 열이 통째로 밀린다(수정 전 실측 348,099 값 셀/1,629 필링). 표에
        #   물리 행이 1개뿐이면(강제해도 본문이 안 남음) 아래 가드가 그대로 막는다.
        n_header = 1
    if n_header >= len(grid_rows):
        # ★2026-08-08(T3.6 2차 보정): 물리 행이 1개뿐이라 위 강제(n_header=1)조차 못 하는
        #   경우 — 헤더 자체가 원래 없는 표다(성호전자 `20240814002619` "순금융비용" 단일행
        #   표, 현대위아 `20240320001675` "납입자본금" 단일행 표 등 실측). 그래도 offset 은
        #   이 행 자신을 본문으로 보고 LV′ 로 구할 수 있다 — 헤더가 없으니 col_label 은
        #   못 채우지만(진짜 없으니 정상), 값 열 위치는 안전하게 나온다. `None` 폴백(offset
        #   강제 0)보다 훨씬 안전하다 — `_grid_body_rows`가 어차피 physical[0]을 라벨로
        #   빼므로, offset 을 안 구하면 그 라벨 폭만큼 값 열이 밀린다.
        n_header = 0
    if not grid_rows[n_header:]:
        return grid_rows, None, None, None

    header_rows = grid_rows[:n_header]
    body_rows = grid_rows[n_header:]
    if note and _R499_FOREIGN_CELL_ENDS_HEADER:
        # R499: the header ends at the first row that prints a foreign amount. The first row stays the header
        # ('구분 | USD 1,000,000' names a loan column). The label width below still comes from `body_rows` of the old
        # boundary: a blank or dash in the rows given back must not move the value columns.
        n_header = next((i for i in range(1, n_header)
                         if any(is_foreign_amount_cell(c.text)
                                or (_R533_FOREIGN_CELL_WITH_TAIL and is_foreign_amount_with_tail_cell(c.text))
                                for c in grid_rows[i][1:] if not c.inherited)), n_header)

    # width — 표 전체 그리드 폭. 위 보정으로 header_rows 가 비어 있을 수 있으니(헤더 없는
    # 표) header_rows 대신 grid_rows 전체에서 구한다 — 정상 표는 헤더도 본문과 같은 폭을
    # 채우므로(HTML 표 관례) 결과가 달라지지 않는다.
    width = 0
    for row in grid_rows:
        for c in row:
            width = max(width, c.grid_col + c.colspan)

    # 라벨 영역 폭(L=offset) — LV′: 본문(물리 셀만, 각 행의 첫 물리 셀=그 행의 라벨은 제외)에서
    # 한 번이라도 금액 또는 placeholder 였던 grid_col 중 가장 왼쪽 것.
    amount_cols: set[int] = set()
    real_amount_cols: set[int] = set()
    for row in body_rows:
        physical = [c for c in row if not c.inherited]
        for c in physical[1:]:                        # physical[0] = 이 행 자신의 라벨 셀
            if parse_amount(c.text, 1) is not None:
                amount_cols.add(c.grid_col)
                real_amount_cols.add(c.grid_col)
            elif split_amount_with_tail(c.text) is not None or is_stacked_amount_cell(c.text):   # R294-d / R296
                amount_cols.add(c.grid_col)
                real_amount_cols.add(c.grid_col)
            elif is_malformed_comma_amount_cell(c.text):   # R414: a comma-broken amount is still an amount column
                amount_cols.add(c.grid_col)
                real_amount_cols.add(c.grid_col)
            elif note and _R510_MULTI_DOT_AMOUNT_COLUMN and _MULTI_DOT_GROUPED_RE.match(c.text.strip()):   # R510
                amount_cols.add(c.grid_col)
                real_amount_cols.add(c.grid_col)
            elif c.text.strip() in _LABEL_REGION_PLACEHOLDERS:
                amount_cols.add(c.grid_col)

    offset = 0
    while offset < width and offset not in amount_cols:
        offset += 1
    if note and _R507_CONTINUATION_AMOUNT_COLUMN:
        col = _continuation_amount_column(body_rows, offset)
        if col is not None:
            offset = col
    # 본문에 금액 후보가 전혀 없으면(amount_cols 공집합) offset==width 로 끝나 호출자가
    # 빈 결과를 낸다 — 구 버전의 "n_amounts==0 → {}" 조기 반환과 동치.

    # R256 (SCE only) - an anchor row that prints a blank cell right after its label (두산밥캣
    # 20170512000497: `2016.12.31 (기말자본)` + empty cell) makes that blank look like an empty value
    # column, so LV' stops one column short and every ROWSPAN-group row is labelled with the group
    # caption. When the header's first cell spans exactly the columns left of the first REAL amount,
    # that span is the label region.
    if use_header_span and header_rows and real_amount_cols:
        first = next((c for c in header_rows[0] if not c.inherited), None)
        if (first is not None and first.grid_col == 0 and first.colspan > offset
                and first.colspan <= min(real_amount_cols)
                and parse_amount(first.text, 1) is None):
            offset = first.colspan

    return grid_rows, n_header, offset, width


def _build_col_labels(table) -> dict[int, str]:
    """헤더 TR 들을 **COLSPAN/ROWSPAN 그리드로 복원**해 {금액열 인덱스: 열 라벨} 반환.

    ★ 왜 필요한가: 자본변동표는 열이 기간이 아니라 자본 구성요소(자본금/자본잉여금/이익잉여금/
    비지배지분/…)다. col_index 만으로는 어느 열인지 알 수 없어 데이터가 무의미해진다.
    XBRL ACONTEXT(ComponentsOfEquityAxis)에도 같은 정보가 있지만 실측 커버리지가 **21.5%**
    뿐이라(Track A 만 마킹) 헤더 복원이 주 경로다.

    헤더는 다단이고 ROWSPAN 이 섞인다 — 단순 COLSPAN 확장만 하면 단마다 길이가 어긋난다:
        TR0: [라벨칸 ROWSPAN=3][자본 COLSPAN=7]
        TR1: [지배기업…지분 COLSPAN=5][비지배지분 ROWSPAN=2][자본 합계 ROWSPAN=2]
        TR2: [자본금][자본잉여금][기타자본항목][이익잉여금][지배지분 합계]
    → HTML 표와 동일한 방식으로 (row, col) 그리드를 채운 뒤 열별로 단을 위→아래 연결한다
    (`table_extractor.expand_table_grid`가 헤더·본문을 **관통하는 하나의 그리드**로 이 계산을
    한다 — 여기서는 그 결과를 재사용할 뿐, 그리드 워크 자체를 다시 하지 않는다).

    헤더 행 = **첫 데이터 행 직전까지**. 데이터 행은 '첫 셀 외에 숫자 셀이 있는 행'으로 본다.
    반환 키는 **금액열 인덱스** — RowData.amounts 인덱스와 맞춘다.

    ★ 라벨 영역 폭(L, 아래에서는 `offset`) 판정 — R11/T1.1(2026-08-07)로 재정의됐다.
    **구 버전(2026-08-07 이전)**은 "데이터 행의 **물리적** 금액 셀 수 최댓값"으로 냈다
    (`all_cells` 인자로 주석/SCE 가 셈법을 조금씩 달리했다 — 인자는 이제 폐지). ROWSPAN
    이어짐·COLSPAN 병합 라벨 행이 있으면 물리적 셀 수 자체가 행마다 원문 열 개수보다
    줄어들어 이 셈법이 깨진다 — 부록 A T16·T17, R11(`docs/PARSING_RULES.md`)이 문서화한
    결함이 정확히 이것이다.

    실측(유진증권 `20220316000791` table 4) — 헤더 [구분(COLSPAN=2)｜제69(당)기｜제68(전)기],
    ROWSPAN 이어짐 행이 섞여 있어 물리 셀 수 기반 계산은 `offset=1`(오답)을 냈지만, 그리드
    폭 4 중 라벨 영역은 실제로 **2**칸이다. 물리 셀 수는 "표 전체에서 가장 넓었던 행이 몇
    칸이었는지"일 뿐 "라벨이 몇 칸인지"를 말해주지 않는다 — 최댓값을 취해도 소용없다.

    **새 규칙(`LV′`, T1.1 확정)** — **헤더 구조가 아니라 본문 값의 유무로 판정한다**: 그리드
    열 중 "본문 전체를 통틀어 파싱 가능한 금액 또는 `-`/공란류 placeholder 가 **한 번도**
    나온 적 없는" 선행 열까지가 라벨 영역이다. 헤더 구조 신호(세로 관통 셀·최하단 행 등)
    만으로는 판정할 수 없다 — 실측 표의 41.8%가 헤더 행 1개뿐이라 그런 구조 신호 자체가
    없다(`docs/plans/note_span_fix_plan_2026-08-07.md` T1.1, 156→800필링·123,475표
    재검증). `LV′`는 결함 없는 표에서 구 `offset`과 95.3% 일치하고, 잔여 4.7%도 저장 결과
    (값·라벨)에 영향이 없음이 구조적으로 보장된다(위 문서 §T1.1 안전성 논증 — `LV′`는
    정의상 진짜 금액 열의 grid_col보다 항상 작거나 같다, 음수 인덱스 발생 불가).

    ★`all_cells` 인자는 폐지됐다(2026-08-07) — 구 셈법에서만 의미가 있었다. `LV′`는 본문
    전체를 다시 훑어 판정하므로 호출자가 물리 셀을 어떻게 골라내든(주석·SCE) 관계없이
    **하나의 규칙**으로 통일된다(핸드오프 §T1.4).
    """
    grid_rows, n_header, offset, width = _grid_header_split(table)
    if n_header is None:
        return {}
    return _label_dict_from_header(grid_rows[:n_header], n_header, offset, width)


# R419: a note table whose header corner cell (over the row-label column) prints only a prior-period word
# ('전기 | 개발비 | 회원권 | ...', a roll-forward table of the prior period) names the period of EVERY value column.
# The column path was built from the value-column cells only, so the word was lost and R411 could not drop the
# prior-period table (it was stored as current). The word leads the column path; current-period corner words
# ('당기') are left as they are (nothing is dropped for them, no stored label changes).
_R419_CORNER_PRIOR_WORD = True
_CORNER_PRIOR = re.compile(r"^(?:전전?기|전분기|전반기|직전기)(?:말|초)?$")

# R461 (2026-12-27): the R419 corner word also counts when (a) a value column has no header of its own (와이투솔루션
# 20220516001650: it stayed current while its siblings were dropped), and (b) the label area spans several header
# columns ('전 기 | 지분율 | ...', '전기 | 회사명 | ...'). The word must be the leftmost cell, and nothing else in the
# header may name a period.
_R461_HEADERLESS_COLUMNS = True
_R461_CORNER_WORD_WITH_STUB_HEADERS = True


def _corner_word_with_stubs(header_rows, offset: int) -> str | None:
    """R461 (b): the leftmost corner cell is a prior-period word, the other corner cells are plain stub headers.
    Note tables only (statement column paths are not touched)."""
    first = next((r for r in header_rows
                  if not all(c.text.replace(" ", "").startswith("(단위") for c in r if c.text.strip())), None)
    cells = sorted((c for c in (first or ()) if not c.inherited and c.grid_col < offset and c.text.strip()),
                   key=lambda c: c.grid_col)
    if len(cells) < 2:
        return None
    word = " ".join(cells[0].text.split())
    if cells[0].grid_col != 0 or not _CORNER_PRIOR.match(word.replace(" ", "")):
        return None
    if any(_ANY_PERIOD_WORD.search(c.text.replace(" ", "")) for c in cells[1:]):
        return None
    if any(_note_scope.period_rank(" ".join(c.text.split())) == 0
           for row in header_rows for c in row if not c.inherited and c.text.strip()):
        return None
    return word


def _corner_prior_word(header_rows, offset: int) -> str | None:
    # only the FIRST header row counts: a banner row the header split swallowed under it ('취득원가:') is no corner word
    first = next((r for r in header_rows
                  if not all(c.text.replace(" ", "").startswith("(단위") for c in r if c.text.strip())), None)
    texts = [" ".join(c.text.split()) for c in (first or ())          # R419-c: a '(단위: 천원)' row above the header is skipped
             if not c.inherited and c.grid_col < offset and c.text.strip()]
    if len(texts) == 0 and _R429_FIRST_VALUE_COL_PRIOR_WORD:
        return _first_value_col_prior_word(first, offset)
    if len(texts) != 1:
        return None
    word = texts[0].replace(" ", "")
    return texts[0] if _CORNER_PRIOR.match(word) else None


# R429 (2026-12-18, 남성 20170515004430 공정가치 수준 표): the corner cell is EMPTY and the first VALUE column header is only a
# prior-period word ('| 전기말 | 수준 1 | 수준 2 | 수준 3 |' - the word heads the total column of a level table and names
# the period of the whole table). Only that one column was read as prior (and dropped), the 수준 columns were stored as
# current. When the other value columns of the header row print no period word at all (and there are at least two of
# them), the word names every value column, as in R419. Roll-forward headers ('전기말 | 증가 | 감소 | 당기말') are untouched.
_R429_FIRST_VALUE_COL_PRIOR_WORD = True
_ANY_PERIOD_WORD = re.compile(r"전전?기|당기|전분기|당분기|전반기|당반기|직전기|전년|당년|당해|전기말|당기말")


def _first_value_col_prior_word(first, offset: int) -> str | None:
    cells = [c for c in (first or ()) if not c.inherited and c.grid_col >= offset and c.text.strip()]
    if not cells:
        return None
    head = min(cells, key=lambda c: c.grid_col)
    if head.grid_col != offset:
        return None
    word = " ".join(head.text.split())
    if not _CORNER_PRIOR.match(word.replace(" ", "")):
        return None
    rest = [" ".join(c.text.split()) for c in cells if c is not head]
    if len(rest) < 2 or any(_ANY_PERIOD_WORD.search(t) for t in rest):
        return None
    return word


# R464 (2026-12-28, 20180515001728 consolidated table 17 '제37(전)기 | 3개월 미만 | ...', 20220816002032 consolidated table 84): the corner cell
# (R419/R461) or the first value header over a blank corner (R429) prints the prior period as a fiscal term. Only a cell that is nothing
# but the term counts. Not read when the header names the current period itself, when a body row is a second header of the current
# period, or when the number is not below the filing's current one (the current period misprinted as '(전)', as in R462).
_R464_CORNER_FISCAL_TERM = True
_TERM_TAIL = r"(?:기|분기|반기|[1-4](?:/4)?분기|말|초|현재|누적)*[:：]?$"
_CORNER_PRIOR_TERM = re.compile(r"^(?:제?\d{1,3}기?\(전[전분반]?(?:기|분기|반기)?(?:말|초)?\)|\(전전?\)(?=[1-4]|반기|분기|기))" + _TERM_TAIL)
_EXACT_CURRENT_WORD = re.compile(r"^당(?:기|분기|반기)(?:말|초)?$")


def _corner_term_word(grid_rows, n_header: int, offset: int, current_no) -> str | None:
    """R464 - '전기' when the header corner prints only a prior fiscal term, else None. `current_no` = function that gives the filing's
    current term number (called only for a table with such a corner)."""
    def bare(c):
        return re.sub(r"^[<\[「『]+|[>\]」』]+$", "", re.sub(r"\s+", "", c.text))

    def names_period(t):
        return bool(_ANY_PERIOD_WORD.search(t) or _CORNER_PRIOR_TERM.match(t) or _note_scope.names_current_term(t))

    header_rows = grid_rows[:n_header]
    first = next((r for r in header_rows
                  if not all(c.text.replace(" ", "").startswith("(단위") for c in r if c.text.strip())), None)
    cells = sorted((c for c in (first or ()) if not c.inherited and c.text.strip()), key=lambda c: c.grid_col)
    if not cells or not _CORNER_PRIOR_TERM.match(bare(cells[0])):
        return None
    if cells[0].grid_col < offset:
        if cells[0].grid_col != 0 or any(names_period(bare(c)) for c in cells[1:] if c.grid_col < offset):
            return None
    elif cells[0].grid_col != offset or len(cells) < 3 or any(names_period(bare(c)) for c in cells[1:]):
        return None
    if any(_EXACT_CURRENT_WORD.match(bare(c)) or _note_scope.names_current_term(bare(c))
           for row in header_rows for c in row if not c.inherited):
        return None
    for row in grid_rows[n_header:]:
        own = [c for c in row if not c.inherited and c.text.strip()]
        if len(own) > 1 and _note_scope.names_current_term(bare(own[0])):
            return None
    no, cur = _note_scope._term_no(bare(cells[0])), current_no()
    return None if no is not None and cur is not None and no >= cur else "전기"


def _filing_term_no(sec_tables, captions: bool = False) -> int | None:
    """R464 - the filing's current term number, read from every header cell of its note tables (the corner cells too).
    `captions` (R465): the text above each table counts too - a filing that names its periods only there has no header term."""
    texts = []
    for tables in sec_tables.values():
        for table, _ in tables:
            if captions:
                texts.append([re.sub(r"\s+", "", t) for t in _CAP_CURRENT_TERM.findall(_lead_text(table))])
            if "당" in "".join(table.itertext()):
                rows, n_header, _, _ = _grid_header_split(table)
                texts.append([c.text for r in rows[:n_header or 0] for c in r if not c.inherited])
    return _note_scope.current_term_no(texts)


# R463 (2026-12-28): the unit behind the prior word can be printed '(단 위 : 천원)' - '나. 전기 (단 위 : 원)' (20170331004459 table 57)
_CAP_UNIT_PAREN = r"\(\s*단\s*위[^)]*\)"
_PRIOR_LEAD_LINE = re.compile(rf"^[-\u2022\u00b7\s]*(전전?기|전분기|전반기|직전기)(?:말)?\s*(?:{_CAP_UNIT_PAREN})?$")


def _lead_text(table) -> str:
    """The text right above a note table: the first non-empty sibling text going up (a pure unit declaration line/table is
    skipped, at most 4 siblings). '' when there is none."""
    prev = table.getprevious()
    steps = 0
    while prev is not None and steps < 4:
        txt = " ".join("".join(prev.itertext()).split())
        if txt and txt.replace(" ", "").startswith("(단위"):
            txt = ""                                  # a pure unit declaration line/table: look further up
        if txt:
            return txt
        prev = prev.getprevious()
        steps += 1
    return ""


def _prior_lead_line(table) -> str | None:
    """R419-b: the text line printed right above a note table is only a prior-period word with an optional unit
    declaration ('- 전기 (단위: 천원)'): the table is the prior-period table. Returns the word or None."""
    txt = _lead_text(table)
    if not txt:
        return None
    m = _PRIOR_LEAD_LINE.match(txt)
    return m.group(1) if m else None


# R440 (2026-12-20, 플레이위드 20140527000071 table 34): DART prints the period of a sibling table pair ('가. 당분기' / '나. 전기') only in
# the paragraph right above the table, with a numbering head ('나. 전기', '② 전분기', '(2) 전기', '(전기)') and often glued to the
# end of a longer paragraph ('…다음과 같습니다.가. 당분기' - the '&cr;' line breaks are deleted by the XML reader). R419-b only read a
# paragraph that is the bare word. The caption must END the text and must be a numbered/bracketed caption (a bare word at the end of
# a sentence is no caption), and it only counts when the table header names no period itself (R411 keeps judging such tables).
_R440_PRIOR_CAPTION_LINE = True
_CAP_WORD = (r"(?:제\s*\d+\s*\(\s*전\s*\)\s*기(?:\s*(?:반기|분기))?"
             r"|전\s*전?\s*기(?:\s*[말초])?|전\s*분\s*기(?:\s*[말초])?|전\s*반\s*기(?:\s*[말초])?|직전\s*기|전년\s*동\s*(?:기|분기|반기))")
_CAP_MARK = (r"(?:[-\u2022\u00b7]|[\u2460-\u2473]|\(\s*\d{1,2}\s*\)|\d{1,2}\s*\)|[가-하]\s*[.)]|\(\s*[가-하]\s*\))")
_CAP_UNIT = rf"(?:{_CAP_UNIT_PAREN})?\s*$"
_CAP_MARKED = re.compile(rf"{_CAP_MARK}\s*(?:[<\[（(「]\s*)?({_CAP_WORD})(?:\s*[>\]）)」])?\s*{_CAP_UNIT}")
_CAP_BARE_ERA = re.compile(rf"^\s*(제\s*\d+\s*\(\s*전\s*\)\s*기(?:\s*(?:반기|분기))?)\s*{_CAP_UNIT}")   # the whole paragraph is '제 5(전) 기'
_CAP_BRACKETED = re.compile(rf"[<\[（(「]\s*({_CAP_WORD})\s*[>\]）)」]\s*{_CAP_UNIT}")


def _caption_word(raw: str) -> str:
    w = re.sub(r"\s+", "", raw)
    m = re.match(r"제\d+\(전\)기(반기|분기)?", w)
    if m:
        return "전" + m.group(1) if m.group(1) else "전기"
    return w


# R520 (2027-01-01, 이노인스트루먼트 20230515000576 separate table 95 '전분기 - (단위: 천원)'): a caption closed by a dash or a footnote mark
# ('- 전분기 -', '(2) 전기말 -', '전기말--', '② 전기(*)') did not END with its prior word, so the prior table was stored as current. One
# closing mark right behind the word is cut off before the R440/R465/R477 captions are read; their other conditions stay.
_R520_CAPTION_CLOSING_MARK = True
_CAP_CLOSING_MARK = re.compile(r"(?<=[기말초)>\]）」])\s*(?:[-\u2013\u2014\u2015\u2212\uff0d\u3161\u2500]{1,3}|\(\s*\*\s*\d*\s*\))\s*(?P<close>[>\]）)」]?)$")
_CAP_ENDS_PRIOR = re.compile(rf"(?:{_CAP_WORD}|\(\s*전\s*[전분반]?\s*(?:기|분기|반기)?\s*[말초]?\s*\)[\s\d/기분반말초]*)\s*[>\]）)」]?$")


def _caption_text(table) -> str:
    """R520: `_lead_text` without the mark that closes a prior-period caption (the unit behind it goes too); else unchanged."""
    txt = _lead_text(table)
    if not _R520_CAPTION_CLOSING_MARK or "전" not in txt:
        return txt
    bare = _CAP_TAIL_UNITS.sub("", txt).rstrip()
    m = _CAP_CLOSING_MARK.search(bare)
    if m is None or not _CAP_ENDS_PRIOR.search(bare[:m.start()]):
        return txt
    return bare[:m.start()] + m.group("close")


def _prior_caption_word(table) -> str | None:
    """R440: the prior-period word of a numbered/bracketed caption that ENDS the paragraph above the table, or None."""
    if not _R440_PRIOR_CAPTION_LINE:
        return None
    txt = _caption_text(table)
    if not txt:
        return None
    for rx in (_CAP_MARKED, _CAP_BRACKETED, _CAP_BARE_ERA):
        m = rx.search(txt)
        if m:
            return _caption_word(m.group(1))
    return None


# R465 (2026-12-28, KPX홀딩스 20251114002002 consolidated tables 19/25 '제19(전)기말 (단위: 원)', '제19(전)3분기 (단위: 원)'): the R440
# caption printed as a fiscal term with anything but '기' / '기 반기' / '기 분기' behind the bracket was not read ('② 제 50(전) 기 3분기',
# '가. 제33(전)기말', '<제22(전)기 1분기>', '2) 제15(전)반기'). The term must END the text and must stand alone, behind a numbering mark, in
# brackets or behind the end of a sentence ('… 제 59(당) 기 3/4분기와 제 58(전) 기 3/4분기' is no caption). A term that is not below the
# filing's current number is not read (the current period misprinted as '(전)', as in R462/R464).
_R465_CAPTION_FISCAL_TERM = True
_TERM_NO_IN_TEXT = r"제?\s*\d(?:\s?\d){0,2}\s*기?\s*"
_CAP_TERM_TAIL = (r"(?:\s*(?:[1-4]\s*(?:/\s*4\s*)?분?\s*기|분\s*기|반\s*기|전\s*[분반]?\s*기|기|말|초|누\s*적|누\s*계|\d{1,2}\s*개월|현재))*"
                  r"(?:\s*\(\s*(?:말|누적|누계|(?:최근\s*)?\d{1,2}\s*개월|(?:감사|검토)\s*받[^)]*|전[분반]?기\s*(?:누적)?)\s*\))?")
_CAP_TERM = re.compile(rf"({_TERM_NO_IN_TEXT}\(\s*전\s*[전분반]?\s*(?:기|분기|반기)?\s*[말초]?\s*\){_CAP_TERM_TAIL})\s*\.?\s*"
                       rf"(?:{_CAP_UNIT_PAREN})?\s*[>\]）)」]?\s*(?:{_CAP_UNIT_PAREN}\s*)*$")
_CAP_TERM_HEAD = re.compile(rf"(?:^|[<\[（(「]|{_CAP_MARK}|[\u2474-\u24e9\u3200-\u327f]|(?:[ivx]+|[a-z]|[\u2160-\u217f]+)\s*\)|\d\s*\.|-\s*\d{{1,2}}"
                            r"|(?:^|\s)\d{1,2}\.\d{1,2}|[.:])\s*$")
_CAP_AFTER_CURRENT = re.compile(rf"\(\s*당[^)]*\){_CAP_TERM_TAIL}[\s<\[（(「·•,/~-]*$")
_CAP_CURRENT_TERM = re.compile(rf"{_TERM_NO_IN_TEXT}\(\s*당\s*[분반]?\s*(?:기|분기|반기)?\s*[말초]?\s*\)")


def _prior_caption_term(table, current_no) -> str | None:
    """R465: '전기' when the text above the table ends with a caption that is a prior fiscal term, else None. `current_no` = function that
    gives the filing's current term number (called only for a table with such a caption)."""
    txt = _caption_text(table)
    m = _CAP_TERM.search(txt) if "전" in txt else None
    if m is None:
        return None
    before = txt[:m.start()]
    if not _CAP_TERM_HEAD.search(before) or _CAP_AFTER_CURRENT.search(before):
        return None
    no, cur = _note_scope._term_no(re.sub(r"\s+", "", m.group(1))), current_no()
    return None if no is not None and cur is not None and no >= cur else "전기"


# R481 (2026-12-29, 대우건설 20220321000645 separate '① 2021년' / '② 2020년'): a sibling pair captioned by the bare year. The table
# captioned with the year before the filing's own, behind a numbering mark, is the prior-period table when an earlier table nearby
# with the same column header is captioned with the filing's own year.
_R481_PRIOR_YEAR_CAPTION = True
_CAP_YEAR = re.compile(rf"{_CAP_MARK}\s*(?:[<\[（(「]\s*)?((?:19|20)\d\d)\s*년(?:\s*도)?(?:\s*(?:[1-4]\s*분\s*기|반\s*기))?"
                       rf"(?:\s*[>\]）)」])?\s*{_CAP_UNIT}")


def _caption_year(table) -> int | None:
    """R481: the year of a bare numbered year caption that ends the text above the table ('② 2020년'), or None."""
    m = _CAP_YEAR.search(_lead_text(table))
    return int(m.group(1)) if m else None


def _prior_year_caption(year, labels: dict, earlier: list, body_rows, fiscal_year: int | None) -> str | None:
    """R481: '전기' when the table is captioned with the previous year and one of the last tables before it, with the same column header,
    is captioned with the filing's own year. `earlier` = [(caption year, column labels)] of the tables loaded so far."""
    if not _R481_PRIOR_YEAR_CAPTION or fiscal_year is None or year != fiscal_year - 1 or not labels:
        return None
    if not any(y == fiscal_year and lb == labels for y, lb in earlier[-3:]):
        return None
    if _header_blocks_prior_caption(labels.values()) or any(
            int(y) >= fiscal_year for l in labels.values() for y in re.findall(r"(?<!\d)20\d\d(?!\d)", l or "")):
        return None
    for row in body_rows:
        own = next((c.text for c in row if not c.inherited and c.text.strip()), "")
        if _note_scope.row_marker(own) == 0 or _note_scope.names_current_term(own):
            return None
    return "전기"


# R459 (2026-12-27, HLB바이오스텝 20230515002065 table 66): a table named prior by the line above it (R419-b/R440) is prior
# in every value column: the word also leads the columns that print no header of their own (they were loaded as current).
_R459_PRIOR_TABLE_WHOLE = True
# R459-b (케이티앤지 20220516002604 table 40): a header that only names PRIOR points ('전기초' | '전반기말' | '전분기분양수익')
# agrees with the caption and should not block R440. ON since 2026-12-27 (decision #22, backfill over 20,000 filings).
_R459B_PRIOR_HEADER_AGREES = True
_CURRENT_PERIOD_WORD = re.compile(r"당기|당분기|당반기|당해|당년")


# R466 (2026-12-28, 20211115002152 consolidated table 11 '나. 제 61(전) 기' over '당기손익-공정가치측정 금융자산'): the 당기 of a profit-or-loss
# item or category name ('당기손익…', '당기순이익', '당기총포괄손익', '당기법인세', '당기근무원가') names no period, so it does not block the prior
# caption. '당기말', '당기 증가', '당기>손익' still do, and so does a header that prints the prior twin of the name ('당기순이익 | 전기순이익').
# ON since 2026-12-28 (decision #23, backfill over 20,000 filings).
_R466_ITEM_NAME_IS_NO_PERIOD = True
_ITEM_NAME_TAIL = (r"\s*(?:기|[1-4]?\s*분\s*기|반\s*기)\s*(?:순\s*손\s*익|순\s*이\s*익|순\s*손\s*실|(?:총\s*)?포\s*괄\s*(?:손\s*익|이\s*익|손\s*실)"
                   r"|총\s*포\s*괄|손\s*익|이\s*익(?!\s*잉\s*여)|손\s*실(?!\s*충\s*당)|법\s*인\s*세|근\s*무\s*원\s*가)")
_CURRENT_ITEM_NAME = re.compile("당" + _ITEM_NAME_TAIL)
_PRIOR_ITEM_NAME = re.compile("전" + _ITEM_NAME_TAIL)
# R477 (c): '당기공사수익금액' (동아제약 20170331004143 consolidated table 125, under '② 전기') is an item name too
_WORK_NAME_TAIL = r"\s*(?:기|분\s*기|반\s*기)\s*공\s*사\s*(?:수\s*익|원\s*가|이\s*익|손\s*익|손\s*실)"
_CURRENT_WORK_NAME = re.compile("당" + _WORK_NAME_TAIL)
_PRIOR_WORK_NAME = re.compile("전" + _WORK_NAME_TAIL)


def _without_item_names(labels: list) -> list:
    """R466: the labels without the 당기 of item names; unchanged when the header also prints such a name for the prior period."""
    if not _R466_ITEM_NAME_IS_NO_PERIOD or any(_PRIOR_ITEM_NAME.search(l or "") for l in labels):
        return labels
    labels = [_CURRENT_ITEM_NAME.sub("손익", l or "") for l in labels]
    if _R477_PRIOR_CAPTION_SENTENCE and not any(_PRIOR_WORK_NAME.search(l) for l in labels):
        labels = [_CURRENT_WORK_NAME.sub("공사", l) for l in labels]         # R477 (c)
    return labels


# R477 (2026-12-29, 판타지오 20200515002440 separate table 33 '(3) 전기 중 투자부동산의 증감내역은 다음과 같습니다.'): (a) the LAST sentence above
# the table opens (behind its numbering mark) with a prior period and introduces the table. A sentence that also names the current period or a
# year not before the filing's own, that only dates an event ('전기 중 발생한 사업결합', the item may still be a current one) or that tells an
# accounting transition ('전기말에 공시된 운용리스약정') is not read. (b) a caption of several prior words ('<전기말 및 전분기>'), with
# '계속' / '누적' / '3개월', or behind a mark R440 does not know ('ⅱ) 전기말', '15-2. 전기말').
# ON since 2026-12-29 (decision #24, backfill over 20,000 filings).
_R477_PRIOR_CAPTION_SENTENCE = True
_CAP_ANY_UNIT = r"[<\[(（]?[^()<>\[\]]{0,12}단\s*위\s*[:：]?[^()<>\[\]]*[>\])）]"
_CAP_TAIL_UNITS = re.compile(rf"(?:\s*{_CAP_ANY_UNIT})+\s*\.?\s*$")
_CAP_SENTENCE_MARK = (r"(?:(?:\(\s*(?:\d{1,2}|[가-하])\s*\)|\d{1,2}(?:\s*[-.]\s*\d{1,2})*\s*[.)]?|[가-하]\s*[.)]|[a-z]\s*\)|[ivx]+\s*\)"
                      r"|[\u2160-\u217f]\s*[.)]?|[\u2460-\u24ff\u3200-\u327f]|[-\u2022\u00b7\u318d])\s*)*")
_CAP_SENTENCE = re.compile(
    rf"^{_CAP_SENTENCE_MARK}(?:전\s*전?\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)\s*"
    r"(?:(?P<balance>말?\s*(?:현재|기준)(?![가-힣]))|(?:말\s*)?(?:중(?=\s)|동안|의(?=\s))).*"
    r"(?:같\s*습니다|같다|같음|내역|내용|현황|명세|변동|증감)\s*[.:]?$")
_CAP_CURRENT_IN_SENTENCE = re.compile(r"당\s*기|당\s*[1-4]?\s*분\s*기|당\s*반\s*기|당\s*해|당\s*년|\(\s*당|보고\s*기간|현재\s*(?:와|및)")
_CAP_EVENT = re.compile(r"(?:한|된|받은|던)\s|사업\s*결합|합병|인수|발행|체결|분할|설립")
_CAP_NO_EVENT = re.compile(r"(?:대한|관한|인한|중요한|(?:인식|발생)\s*(?:한|된))\s")       # '…에 대한', '전기 중 발생한 무형자산의 변동내역'
_CAP_TRANSITION = re.compile(r"운용\s*리스|최초\s*적용|재\s*작성|오류|소급|이월|전환일|대비|비교|매출액의|이후")
_CAP_WORDS = re.compile(
    rf"(?P<word>{_CAP_WORD})(?:\s*(?:및|와|과|[,，/·])\s*{_CAP_WORD})*(?:\s*[,，]?\s*(?:계속\s*;?|누적|[369]\s*개월))?"
    r"(?:\s*\(\s*(?:검토|감사)\s*받[^)]*\))?\s*[>\]）)」]?\s*$")


def _last_sentence(txt: str) -> str:
    return re.split(r"(?<=다)\s*\.\s*(?=\S)", _CAP_TAIL_UNITS.sub("", txt).strip())[-1]


# R477-b (2026-12-31, 킵스파마 20220812000950 separate table 21 '(2) 유형자산 담보제공 내역전기말 현재 ... 다음과 같습니다.'): the '&cr;' line
# break between a sub-heading and the sentence is deleted by the XML reader, so the sentence does not open the text. Only a heading
# that ends in one of these nouns with the prior word glued to it (no space) is cut off; '당기와전기 중' stays untouched.
_R477B_GLUED_HEADING = True
_CAP_GLUED_HEADING = re.compile(r"(?:내역|현황|내용|명세|정보)(?=전\s*전?\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)")


# R477-b second form (킵스파마 20221111000820): '당분기말 현재 ... 유형자산은 없으며, 전기말 현재 ... 내역은 다음과 같습니다.' says the current
# period has nothing, so what follows is the prior table. The clause up to '없으며' is cut off.
_CAP_NONE_NOW_CLAUSE = re.compile(r"당\s*(?:기|분\s*기|반\s*기)\s*말?\s*현재[^.]*?없(?:으며|고)\s*[,，]?\s*"
                                  r"(?=전\s*전?\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)")


# R526 (2027-01-01, 대성홀딩스 20211123000312 consolidated table 34 '가. 매도가능증권의 내역 -전기의 보고기간종료일 현재 … 다음과 같습니다'):
# (a) a sub-heading may be joined to the sentence by a dash. (b) '보고기간' alone is the CURRENT reporting period, but the reporting date
# named right behind a prior word ('전기의 보고기간종료일 현재', '전기 보고기간말 현재') is the prior period's own: it is read as '전기말 현재'.
# A short heading glued in front of that phrase ('6-5 상품선물전분기 보고기간종료일 현재') is cut off.
_R526_PRIOR_REPORTING_DATE = True
_CAP_DASHED_HEADING = re.compile(r"(?:내역|현황|내용|명세|정보)\s*[-\u2013\u2014\u2015\u2212\uff0d]\s*"
                                 r"(?=전\s*전?\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)")
_CAP_PRIOR_REPORTING_DATE = re.compile(r"(전\s*전?\s*기|전\s*분\s*기|전\s*반\s*기|직전\s*기)\s*(?:말\s*)?(?:의\s*)?보고\s*기간\s*(?:종료일|말)\s*"
                                       r"(?=(?:현재|기준)(?![가-힣]))")
_CAP_GLUED_NOUN = re.compile(r"[가-힣)](?<![와과및은는이가의])$")


def _own_reporting_date(sentence: str) -> str:
    """R526 (b): `sentence` with the prior period's own reporting date written as '전기말', without a short heading glued to it."""
    m = _CAP_PRIOR_REPORTING_DATE.search(sentence) if _R526_PRIOR_REPORTING_DATE else None
    if m is None:
        return sentence
    head, rest = sentence[:m.start()], f"{m.group(1)}말 {sentence[m.end():]}"
    if len(head) <= 30 and _CAP_GLUED_NOUN.search(head) and not re.search(r"당|분\s*기|반\s*기|보고\s*기간|현재", head):
        return rest
    return head + rest


def _after_glued_heading(sentence: str) -> str:
    """R477-b: `sentence` without the sub-heading glued in front of its prior-period word, and without a leading 'the current
    period has none' clause; unchanged when there is neither."""
    if not _R477B_GLUED_HEADING:
        return sentence
    cuts = list(_CAP_GLUED_HEADING.finditer(sentence))
    if not cuts and _R526_PRIOR_REPORTING_DATE:
        cuts = list(_CAP_DASHED_HEADING.finditer(sentence))                # R526 (a)
    cut = sentence[cuts[-1].end():] if cuts else sentence
    m = _CAP_NONE_NOW_CLAUSE.search(cut)
    return cut[m.end():] if m else cut


def _prior_caption_sentence(table, body_rows, labels, fiscal_year: int | None) -> str | None:
    """R477: '전기' when the text above the table introduces it as a prior-period table, else None. The caller has already checked that the
    header names no current period; a body row that is a current-period marker, or a header year of the filing, keeps the table too."""
    if not _R477_PRIOR_CAPTION_SENTENCE:
        return None
    txt = _caption_text(table)
    if "전" not in txt:
        return None

    def recent_year(t):
        return fiscal_year is not None and any(int(y) >= fiscal_year for y in re.findall(r"(?<!\d)20\d\d(?!\d)", t or ""))

    last = _own_reporting_date(_last_sentence(txt))                        # R526 (b)
    m = _CAP_SENTENCE.match(last)
    if m is None:
        cut = _after_glued_heading(last)                                   # R477-b
        m = _CAP_SENTENCE.match(cut) if cut != last else None
        if m:
            last = cut
    if m:
        plain = _CURRENT_ITEM_NAME.sub("손익", last)
        if (_CAP_CURRENT_IN_SENTENCE.search(plain) or _CAP_TRANSITION.search(plain) or recent_year(plain)
                or (not m.group("balance") and _CAP_EVENT.search(_CAP_NO_EVENT.sub("", plain)))):
            return None
    else:
        bare = _CAP_TAIL_UNITS.sub("", txt)
        m = _CAP_WORDS.search(bare)
        if m is None or not _CAP_TERM_HEAD.search(bare[:m.start()]) or _CAP_AFTER_CURRENT.search(bare[:m.start()]):
            return None
    if any(recent_year(l) for l in labels):
        return None
    for row in body_rows:
        own = next((c.text for c in row if not c.inherited and c.text.strip()), "")
        if _note_scope.row_marker(own) == 0 or _note_scope.names_current_term(own):
            return None
    return "전기"


def _header_blocks_prior_caption(labels) -> bool:
    """True when the column path says something about the period that the caption above must not override."""
    labels = _without_item_names(list(labels))
    if any(_note_scope.names_current_term(l) for l in labels):      # R462: '제 52(당) 기 | 제 51(전) 기' names its periods itself
        return True
    if _R459B_PRIOR_HEADER_AGREES:
        return any(_CURRENT_PERIOD_WORD.search(l or "") or _note_scope.period_rank(l) == 0 for l in labels)
    return any(_ANY_PERIOD_WORD.search(l or "") or _note_scope.period_rank(l) is not None for l in labels)


# R536 (2027-01-02, order 0086, 20150327000866 consolidated table 8041 '(전기)' over '구분 | 기초 | 증가 | 상각 | … | 당기말'): a company reuses the
# header of the current table for the prior one, so the names of its movement columns ('당기말', '당기초', '당기상각액', '당기말 순자산') kept the
# prior caption from being read. Such a header does not block the caption when it is no comparison of two periods and either
# (a) names a movement ('기초 | … | 당기말', '당기초 | … | 전기말') or only figures that carry the word in their name, with no prior word, or
# (b) one of the last 3 tables before it prints the same header under a caption of the CURRENT period (the header is a template).
# A fiscal term '제 N(당) 기', a year of the filing or a current-period body row keeps the table, as before.
_R536_TEMPLATE_HEADER_UNDER_PRIOR_CAPTION = True
_R536_CUR = r"(?:당(?:기|[1-4]?분기|반기|해|년))"
_R536_PRI = r"(?:직?전전?(?:기|[1-4]?분기|반기)|전년동?(?:기|분기|반기)?)"
_R536_BARE_CURRENT = re.compile(rf"^{_R536_CUR}(?P<point>말|초)?(?:현재)?$")
_R536_PRIOR_WORD = re.compile(rf"{_R536_PRI}|\(전")
_R536_CURRENT_CAPTION = re.compile(r"당\s*(?:기|[1-4]?\s*분\s*기|반\s*기)|\(\s*당")
_R536_PRIOR_CAPTION = re.compile(r"전\s*전?\s*(?:기|[1-4]?\s*분\s*기|반\s*기)|\(\s*전|전년")


def _template_header(labels) -> tuple:
    """R536: the column paths without white space, every current-period word written '당기' (a prior table may keep '당분기말' or print '당기말')."""
    return tuple(re.sub(_R536_CUR, "당기", re.sub(r"\s+", "", l or "")) for l in labels)


def _names_current_caption(table) -> bool:
    """R536: the last sentence above the table names the current period and no prior one."""
    last = _last_sentence(_lead_text(table))
    return bool(_R536_CURRENT_CAPTION.search(last)) and not _R536_PRIOR_CAPTION.search(last)


# '전기말 현재 진행중이었던 … 회계추정변경에 따른 공사손익 변동금액' over '당기영향 | 향후영향' (20181114000690 consolidated table 53) is a CURRENT
# disclosure about what existed at the prior end: under such a sentence only the template twin (b) counts.
_R536_PRIOR_END_SENTENCE = re.compile(r"전\s*(?:기|분\s*기|반\s*기)\s*말?\s*(?:현재|기준).*[가-힣]")


def _header_is_template(labels, body_rows, earlier: list, fiscal_year: int | None, caption: str = "") -> bool:
    """R536: True when the current-period words of the header name the table's own columns, so a prior caption above still decides.
    `earlier` = [(is under a current caption, `_template_header`)] of the tables before this one in the section, `caption` = the text above."""
    if not _R536_TEMPLATE_HEADER_UNDER_PRIOR_CAPTION:
        return False
    labels = list(labels)
    if any(_note_scope.names_current_term(l) for l in labels) or (fiscal_year is not None and any(
            int(y) >= fiscal_year for l in labels for y in re.findall(r"(?<!\d)20\d\d(?!\d)", l or ""))):
        return False
    for row in body_rows:
        own = next((c.text for c in row if not c.inherited and c.text.strip()), "")
        if _note_scope.row_marker(own) == 0 or _note_scope.names_current_term(own):
            return False
    paths = [re.sub(r"\s+", "", l or "") for l in _without_item_names(labels)]
    prior = [i for i, p in enumerate(paths) if _R536_PRIOR_WORD.search(p)]
    current = [i for i, p in enumerate(paths) if re.search(_R536_CUR, p)]
    opening = [i for i, p in enumerate(paths) if "초" in p and re.search(rf"(?:기|{_R536_CUR})초", p)]
    if prior:
        # '당기초 | … | 전기말' says itself that it ends at the prior period's end
        if (current and opening and max(current) < min(prior) and min(current) in opening and min(prior) - max(current) > 1
                and all(re.search(rf"{_R536_PRI}말", paths[i]) for i in prior)):
            return True
        # '전기말 | movements | 당기말' is a roll-forward; any other header with both words compares two periods
        if not current or not (max(prior) + 1 < min(current) and all(re.search(rf"{_R536_PRI}[말초]", paths[i]) for i in prior)):
            return False
    else:
        bare = {m.group("point") or "" for p in paths for s in p.split(">") if (m := _R536_BARE_CURRENT.match(s.strip("()[]<>:：")))}
        if ("" not in bare and (not bare or (opening and len(paths) >= 3))
                and not _R536_PRIOR_END_SENTENCE.search(_last_sentence(caption))):
            return True
    mine = _template_header(labels)
    return any(cur and head == mine for cur, head in earlier[-3:])


def _lead_column_labels(labels: dict[int, str], lead: str, n_cols: int) -> dict[int, str]:
    """R419-b: `lead` heads the column path of every value column (R459: also of the columns without a header)."""
    out = {i: (l if l.split(">")[0] == lead else f"{lead}>{l}") for i, l in labels.items()}
    if _R459_PRIOR_TABLE_WHOLE:
        for i in range(n_cols):
            out.setdefault(i, lead)
    return out


def _label_dict_from_header(header_rows, n_header: int, offset: int, width: int) -> dict[int, str]:
    """`_grid_header_split`이 이미 나눈 헤더 구간·offset·width로 {금액열 인덱스: 열 라벨}을
    만든다 — `_build_col_labels`(테이블 전체를 받는 공개 진입점)와 `_emit_note_lines`
    (본문 행 산출과 **같은 한 번의 `_grid_header_split` 호출**을 공유해야 하는 호출자, T1.3)
    양쪽에서 쓴다. 순수 함수 — 여기서 그리드를 다시 만들지 않는다.
    """
    # 물리 셀만 자기 (rowspan×colspan) 영역에 텍스트를 새긴다(상속 칸은 origin 텍스트를 이미
    # 복사해 두므로 다시 채울 필요 없음 — 중복 방지를 위해 물리 셀만).
    grid: dict[tuple[int, int], str] = {}
    for hi, row in enumerate(header_rows):
        if _R418_DASH_ROW_THEN_PERIOD_HEADER and hi > 0 and _is_dash_only_row(row):
            continue                         # R418: the dash row is no column header level
        for c in row:
            if c.inherited:
                continue
            txt = " ".join(c.text.split())
            if not txt:
                continue
            for dr in range(c.rowspan):
                for dc in range(c.colspan):
                    grid[(c.grid_row + dr, c.grid_col + dc)] = txt

    corner_prior = _corner_prior_word(header_rows, offset) if _R419_CORNER_PRIOR_WORD else None
    out: dict[int, str] = {}
    for col in range(offset, width):
        parts: list[str] = []
        for r in range(n_header):
            t = grid.get((r, col))
            if t and (not parts or parts[-1] != t):  # 같은 셀이 세로로 늘어난 중복 제거
                parts.append(t)
        if parts:
            if corner_prior and parts[0] != corner_prior:
                parts.insert(0, corner_prior)        # R419: the corner cell names the prior period
            out[col - offset] = ">".join(parts)      # 금액열 인덱스로 변환
    return out


def _note_heading(table) -> str | None:
    """주석 표 직전의 제목/설명 텍스트(section_path 로케이터). **위치 기록**이지 추측 아님.

    앞 형제를 8개까지 거슬러 첫 '실질' 텍스트를 취한다. **순수 단위선언 라인('(단위: 천원)'
    등)은 건너뛴다** — 그건 표 사이에 끼는 메타행이라 로케이터로 쓸모없고, 단위는 이미
    adecimal 로 잡혔다. 단위선언만 있고 설명이 없으면 그 단위선언이라도 반환(무보다 나음).

    주석 제목은 '33. 매출'·설명문장 등 형태가 제각각이라 정제하지 않고 원문 그대로 담는다."""
    prev = table.getprevious()
    steps = 0
    unit_only_fallback: str | None = None
    while prev is not None and steps < 8:
        txt = " ".join("".join(prev.itertext()).split())
        if txt:
            # 순수 단위선언 라인은 건너뛰고 설명 제목을 찾는다.
            stripped = txt.replace(" ", "")
            is_unit_only = detect_unit_declaration(txt) is not None and (
                stripped.startswith("(단위") or (len(stripped) <= 20 and "단위" in stripped)
            )
            if is_unit_only:
                if unit_only_fallback is None:
                    unit_only_fallback = txt[:255]
            else:
                return txt[:255]
        prev = prev.getprevious()
        steps += 1
    return unit_only_fallback


# R284 - SCE/note grid rows whose label cells continue by ROWSPAN from the previous row take that
# row's own label (e.g. 지분법자본변동>지분법자본변동), not the outermost group cell (`자본의 변동`).
_R284_CONTINUATION_ROW_OWN_LABEL = True
_R424_BLANK_OWN_CELL_INHERITED_LABEL = True
_R382_SCE_BLANK_LABEL_ROWS = True      # R382: SCE rows with a blank label but printed amounts


_TOTAL_WORD_CELL = re.compile(r"^(?:합\s*계|소\s*계|총\s*계|계)$")


def _value_area_total_label(physical, offset: int) -> str:
    """R295-b - the text of the first value-area cell of the row that is only a total word
    ('합 계', '소계', '계'); '' if there is none."""
    for c in physical:
        if c.grid_col >= offset and _TOTAL_WORD_CELL.match((c.text or "").strip()):
            return c.text.strip()
    return ""


# R479 (2026-12-29)
_R479_MERGED_LABEL_AMOUNT = True
_R479_GROUPED_AMOUNT = re.compile(r"^(?:\(\s*\d{1,3}(?:,\d{3})+\s*\)|[-△]?\s*\d{1,3}(?:,\d{3})+)$")


def _merged_label_amount_cell(cell, row, offset: int):
    """R479: `cell` when it prints a comma-grouped amount, starts inside the label area (never in column 0),
    ends exactly on the first amount column, and a text cell to its left names the row; else None."""
    if not (0 < cell.grid_col < offset and cell.grid_col + cell.colspan == offset + 1):
        return None
    if not _R479_GROUPED_AMOUNT.match(cell.text.strip()):
        return None
    left = [c.text.strip() for c in row if c.grid_col < cell.grid_col and c.text.strip()]
    if not left or any(_R479_GROUPED_AMOUNT.match(t) for t in left):
        return None
    return cell


def _grid_body_rows(
    table, grid_rows, n_header: int, offset: int, *,
    multiplier: int = 1, allow_date_label: bool = False, keep_header_rows: bool = True,
    rcept_no: str | None = None, continuation_own_label: bool = False,
    no_dot_repair_cols: frozenset = frozenset(),
    blank_first_label_fallback: bool = False,
    blank_label_rows: list | None = None,
    row_starts: list | None = None,
    decimal_cols: frozenset = frozenset(),                  # R518: 기준가 / 환율 columns print real decimals
) -> list[RowData]:
    """`expand_table_grid`의 본문(헤더 이후) 그리드 행을 `RowData`로 변환한다(R11) —
    주석(`_emit_note_lines`, T2.4)·SCE(`_emit_sce_lines`, T2.5) **공용**. T1.4가 "L 규칙은
    LV′ 하나로 통일(노트·SCE 공용 그리드 확장 유틸, 배선은 각자)"이라 정한 대로, 그리드
    워크는 여기 하나로 묶고 호출부별 차이(단위 배수·헤더행 처리)만 인자로 받는다.

    ★ 이게 결함을 실제로 고치는 지점이다. 옛 경로(`extract_rows`)는 각 행의 **물리적** 셀
    위치를 그대로 `amounts` 인덱스로 썼다 — ROWSPAN 이어짐 행은 물리적 셀 수가 줄어들어 그
    인덱스가 진짜 열보다 왼쪽으로 밀린다(R11 본문, 텔코웨어 실측 — 미수수익 행의
    442,190/470,100 이 물리 위치 0·1 로 저장되던 것). 여기서는 각 값 셀의 **진짜
    grid_col**(`expand_table_grid`가 이미 계산해 둠)에서 `offset`을 빼 `col_idx`를 정한다 —
    `offset`은 `_build_col_labels`/`_label_dict_from_header`가 쓰는 것과 **반드시 같은
    값**이어야 하므로(T1.3), 호출자가 `_grid_header_split`을 **한 번만** 호출해 여기와
    공유한다(이 함수는 다시 계산 안 함).

    T1.2 결정(상속 안 함) — `label_raw`는 **이 행 자신의 첫 물리 셀** 그대로 쓴다. 옛
    코드도 실은 이미 그랬다(`_get_cells(tr)[0]`은 물리 셀 기준이라 ROWSPAN 을 상속받지
    않는다) — 바뀌는 건 값 열 산출뿐, 라벨은 무변경이다.

    각 값 후보 셀이 `offset` 보다 왼쪽 grid_col 이면(=라벨 영역 안의 텍스트 열, 예: 유진증권
    표의 '거래처'류) 건너뛴다 — `LV′`의 안전성 논증(T1.1)대로 이런 셀은 애초에 금액으로
    파싱되지 않으므로 버려도 정보 손실이 없다(음수 col_idx 로 배열을 역방향 인덱싱하는 버그도
    막는다). 이게 옛 `preserve_col_positions=True`(SCE)가 하려던 것을 **더 정확히** 한다 —
    필터링된 위치가 아니라 진짜 그리드 열을 그대로 쓰므로, 이 인자 자체가 필요 없어졌다.

    Args:
        table: 원본 TABLE 요소 — `raw_indent`(원문 선행공백, section_path/depth 신호)는
            `expand_table_grid`가 버리므로(텍스트만 `.strip()` 해 담는 최소가공 계약, T2.2)
            원 TR을 다시 대조해 구한다.
        grid_rows: 호출자가 `_grid_header_split(table)`로 이미 만든 전체 그리드(헤더+본문).
        n_header: 헤더 구간 행 수 — `grid_rows[n_header:]`가 본문.
        offset: `_build_col_labels`와 공유하는 라벨 영역 폭(`LV′`).
        multiplier: 값 셀을 파싱할 때 바로 곱할 배수. 주석은 옛 `extract_rows(multiplier=1,
            ...)`과 동일하게 **×1**로 원문만 확보하고 호출부가 열별 배수로 다시 파싱한다
            (`units.py`, 표마다 열 단위가 다를 수 있어서). SCE는 표 전체가 단일 배수라
            (옛 `extract_rows(multiplier=unit, ...)`과 동일하게) 여기서 바로 최종값을 낸다.
        allow_date_label: True 면 날짜 라벨을 헤더 판정에서 뺀다(`_header_rule_name`
            `allow_date_label`) — **SCE 전용**. 기초/기말 잔액 행의 라벨이 날짜라 이 규칙이
            켜져 있으면 그 앵커 행이 통째로 사라진다(옛 `date_labels_ok=True`와 동일).
        keep_header_rows: False 면 `header_hint` 가 붙는 행을 **버린다**(옛 SCE 기본,
            `extract_rows(keep_header_rows=False 기본)`). True(주석 기본, F2)면 버리지 않고
            hint 만 기록한다.
        blank_label_rows: R476 - 라벨이 비어 버리는 행의 (다음 행의 row_order, 칸 글) 을 여기에 남긴다.
        row_starts: R495 - 본문 원문 행마다 (첫 row_order, 격자 열별 칸 글) 을 여기에 남긴다.
    """
    trs = table_direct_rows(table)          # expand_table_grid 내부와 같은 순서(순수 함수)
    body_rows = grid_rows[n_header:]
    body_trs = trs[n_header:]

    out: list[RowData] = []
    row_order = 0
    last_own_label_cols: list[int] = []     # R284 - label-region columns of the last row with its own label
    for tr, row in zip(body_trs, body_rows):
        physical = [c for c in row if not c.inherited]
        if not physical:
            continue                        # ROWSPAN 이 이 행 전체를 흡수(자기 물리 셀 없음)
        if row_starts is not None:
            row_starts.append((row_order, [c.text for c in row]))                        # R495

        # R479 (notes only): a printed amount cell that starts in the label area and ends exactly on the first
        # amount column (KRW amount merged over 'currency | amount': ROWSPAN 'KEB하나은행' | COLSPAN=2 '1,377,561')
        # is the value of that column, not a label. The label is what the cells to its left print (ROWSPAN carry).
        merged_amount = None
        if _R479_MERGED_LABEL_AMOUNT and blank_first_label_fallback:
            merged_amount = _merged_label_amount_cell(physical[0], row, offset)
        # ★R166(2026-09-23, 설계 개정 R166-c) — **라벨 칸이 ROWSPAN 으로 이어지는
        #   두 번째 물리행**의 값이 통째로 버려졌다. 그 행에는 자기 라벨 칸이 없어
        #   `physical[0]` 이 첫 **금액** 칸이 되고, 그 텍스트가 비면 아래
        #   `if not label: continue` 가 행 전체를 값째로 버린다. 상속 칸은 origin
        #   텍스트를 이미 들고 있으므로(`_label_dict_from_header` 주석) 라벨은 복원된다.
        #
        #   ★**직전 행에 병합하지 않는다. 상속 라벨을 붙여 별도 행으로 낸다.**
        #   처음엔 "한 논리행이 두 물리행으로 쪼개진 것" 으로 보고 직전 행의 빈 열(및
        #   0 인 열)을 채우게 했다가, 그 전제가 틀린 실측을 만났다 — SK이노베이션
        #   20260316000827 [별도] SCE:
        #
        #     라벨행    기타자본구성요소 16,264,649 · 자본합계 16,264,649   ← 자기완결
        #     이어짐행  이익잉여금 17,201,204 · 기타자본구성요소 (17,201,204)
        #               · 자본합계 0                                      ← 자기완결
        #
        #   같은 캡션 아래 **서로 다른 두 변동**(평가손익 증가 / 이익잉여금↔기타자본
        #   재분류)이고 **각각 항등식이 닫힌다**. 병합하면 둘이 섞여 `17,201,204 +
        #   16,264,649 = 33,465,853` 인데 합계는 `0` 인 **날조된 행**이 나온다.
        #   그래서 병합을 폐기했다 — 원문이 두 행으로 인쇄한 것을 두 행으로 전사한다.
        #   덮어쓰기가 없으니 기존 값이 바뀔 일도 없다(가산적).
        #
        #   실측 근거: 이슈#34 SK이노베이션 20240320000950 · 이슈#35 한미반도체
        #   20230814001921(camp_run 발견·화면대조로 렌더 괴리 아님 확인).
        is_continuation = (offset > 0
                           and not any(c.grid_col < offset for c in physical))
        if merged_amount is not None:
            is_continuation = True                  # no own label cell: same handling as a ROWSPAN second row
            label = ">".join(c.text.strip() for c in row
                             if c.grid_col < merged_amount.grid_col and c.text.strip())
        elif is_continuation:
            label = next((c.text for c in row
                          if c.grid_col < offset and c.text.strip()), "")
            if continuation_own_label and _R284_CONTINUATION_ROW_OWN_LABEL and last_own_label_cols:
                # R284 - the second physical row of a ROWSPAN label carries the label cells the
                # previous row printed itself (same columns), not the outermost group cell.
                own = [c.text.strip() for c in row
                       if c.grid_col in last_own_label_cols and c.inherited and c.text.strip()]
                if own:
                    label = ">".join(own)
            if not label.strip() and blank_first_label_fallback:
                label = _value_area_total_label(physical, offset)     # R295-b (notes only)
            if not label.strip():
                if blank_label_rows is not None:
                    blank_label_rows.append((row_order, [c.text for c in physical]))     # R476
                continue                # 라벨을 복원할 수 없으면 종전대로 버린다
        else:
            label = physical[0].text
        # ★순서는 옛 `extract_rows`와 동일해야 한다: header_hint 판정·드롭 → 제목행 가드 →
        #   label 공백 가드. 셋 다 "이 행을 아예 버릴지"를 정하는 게이트라 순서가 바뀌면
        #   드문 조합(예: 빈 라벨인데 헤더 패턴)에서 결과가 갈릴 수 있다. header_hint 는
        #   **physical[0] 하나만** 본다(아래 R135 다중 라벨 조인 이전 시점) — 뒤에 붙는
        #   구체 라벨까지 합치면 header_hint 정규식(예: "구분과목")이 새로 오탐할 위험이
        #   있어 보수적으로 유지한다.
        header_hint = _header_rule_name(label.strip(), allow_date_label=allow_date_label)
        if header_hint and not keep_header_rows:
            continue                        # 옛 SCE 기본 동작(keep_header_rows=False)
        if _is_fs_title_row([c.text for c in physical]):
            continue                        # 재무제표 이름만 있는 제목 행(기존과 동일 가드)
        if blank_first_label_fallback and not is_continuation and not label.strip():
            # R295 (notes only): the row's own first cell is blank (a physical blank, not a ROWSPAN)
            # but another label-area cell has text ('' | '리스부채 합계') - that text is the label.
            label = ">".join(c.text.strip() for c in physical
                             if c.grid_col < offset and c.text.strip())
            if not label.strip():
                label = _value_area_total_label(physical, offset)     # R295-b: '합 계' in a value column
            if not label.strip() and _R424_BLANK_OWN_CELL_INHERITED_LABEL:
                # R424: the row has a physical BLANK label-area cell ('' next to a ROWSPAN label cell of the row
                # above: '제주축산농협' | '운전자금' / '' | 5.14 | 2,460,000), so it is no R166 continuation row; the
                # label the ROWSPAN carries over is printed structure, take it (same as a continuation row)
                label = ">".join(c.text.strip() for c in row
                                 if c.grid_col < offset and c.inherited and c.text.strip())
        if not label:
            # R382 - SCE only (keep_header_rows=False): a blank label cell with printed amounts is
            # a printed unlabeled row; keep it with label ''. Notes (keep_header_rows=True) still
            # drop blank-label rows (mostly spacers).
            if not (_R382_SCE_BLANK_LABEL_ROWS and not keep_header_rows and not is_continuation
                    and any(c.grid_col >= offset
                            and parse_amount(c.text.replace(_STACK, " "), multiplier) is not None
                            for c in physical[1:])):
                if blank_label_rows is not None:
                    blank_label_rows.append((row_order, [c.text for c in physical]))         # R476
                continue

        # ★R135(2026-09-16) — 라벨 영역(grid_col < offset)에 물리 셀이 둘 이상인 행은
        #   ROWSPAN 카테고리 헤더("자본의 변동")와 그 아래 구체 항목명("배당금지급")이
        #   같은 행에 나란히 있는 경우다. physical[0]만 쓰면 두 번째 이후 라벨 셀이
        #   통째로 유실된다(값으로도 안 읽힘 — offset 정의상 라벨 영역엔 원래 금액이
        #   나온 적이 없어 안전하게 라벨로만 합칠 수 있다). 원익피앤이 20161128000288
        #   실측 — SCE "자본의 변동" 행이 실은 "자본의 변동>배당금지급"(원문 확인,
        #   금액은 원래도 정확했다 — 라벨 텍스트만 부정확했음). 헤더 다단 조인
        #   (`_label_dict_from_header`)과 같은 ">" 관례를 본문 행에도 적용한다.
        label_region_cells = [c for c in physical if c.grid_col < offset]
        if not is_continuation:
            last_own_label_cols = [c.grid_col for c in label_region_cells]
        if not is_continuation and len(label_region_cells) > 1:
            joined = ">".join(
                c.text.strip() for c in label_region_cells if c.text.strip())
            if joined:
                label = joined

        # ★이어짐 행은 `physical[0]` 자체가 첫 금액 칸이다(라벨 칸이 없다) —
        #   `physical[1:]` 로 자르면 그 값을 잃는다.
        value_cells = [c for c in (physical if is_continuation else physical[1:])
                       if c.grid_col >= offset]
        if merged_amount is not None:
            value_cells = [replace(merged_amount, grid_col=offset, colspan=1)] + value_cells
        max_idx = max((c.grid_col - offset for c in value_cells), default=-1)
        sub = (_stacked_subrows(label, value_cells, offset)
               if (_STACK in label and not is_continuation and len(label_region_cells) == 1) else None)
        vsub = None
        if (_R296C_STACKED_VALUE_CELLS and not is_continuation and physical and _STACK not in physical[0].text
                and any(_STACK in c.text for c in value_cells)):
            vsub = _stacked_value_subrows(label, value_cells, offset, label_region_cells)
        if vsub is not None and vsub[1]:
            # R296-c: the non-stacked cells keep the row's own label (one base row), each printed stacked line
            # becomes its own row 'label>name'.
            base_cells, vsubs = vsub
            groups = ([(label, {c.grid_col - offset: c.text for c in base_cells if c.text.strip()})]
                      if any(c.text.strip() for c in base_cells) else [])
            for sub_label, line_cells in groups + vsubs:
                raw_sub = [""] * (max_idx + 1)
                for ci, txt in line_cells.items():
                    raw_sub[ci] = txt
                raw_sub = apply_source_typo_fixes(raw_sub, rcept_no)
                raw_sub = _join_split_leading_digit_by_row_sum(raw_sub)
                raw_sub = _repair_dot_grouped_cells(raw_sub, sub_label, no_dot_repair_cols)
                amt_sub = [parse_amount(t, multiplier) if t else None for t in raw_sub]
                for _i in unresolved_dot_cell_indices(raw_sub, sub_label, decimal_cols):
                    if _i < len(amt_sub):
                        amt_sub[_i] = None
                out.append(RowData(
                    account_name=sub_label.lstrip(), amounts=amt_sub, raw_amounts=raw_sub,
                    header_hint=None, row_order=row_order, indent_level=_detect_indent(label),
                    raw_indent=_first_cell_indent(tr),
                ))
                row_order += 1
            continue
        if sub is not None:
            # R296: one source row packs several logical rows - one RowData per printed line
            # R509: the cells the reader left unmarked print once for the whole group - one base row, glued label
            group_cells = {c.grid_col - offset: c.text for c in value_cells
                           if _R509_ONE_AMOUNT_COLUMN and _STACK not in c.text and c.text.strip() not in ("", "-")}
            if group_cells:
                sub = [(label.replace(_STACK, " "), group_cells)] + sub   # same text as its ROWSPAN rows
            for sub_label, line_cells in sub:
                raw_sub = [""] * (max_idx + 1)
                for ci, txt in line_cells.items():
                    raw_sub[ci] = txt
                raw_sub = apply_source_typo_fixes(raw_sub, rcept_no)
                raw_sub = _join_split_leading_digit_by_row_sum(raw_sub)
                raw_sub = _repair_dot_grouped_cells(raw_sub, sub_label, no_dot_repair_cols)
                amt_sub = [parse_amount(t, multiplier) if t else None for t in raw_sub]
                for _i in unresolved_dot_cell_indices(raw_sub, sub_label, decimal_cols):
                    if _i < len(amt_sub):
                        amt_sub[_i] = None
                out.append(RowData(
                    account_name=sub_label.lstrip(), amounts=amt_sub, raw_amounts=raw_sub,
                    header_hint=None, row_order=row_order, indent_level=_detect_indent(sub_label),
                    raw_indent=_first_cell_indent(tr),
                ))
                row_order += 1
            continue
        amounts: list[int | None] = [None] * (max_idx + 1)
        raw_amounts: list[str] = [""] * (max_idx + 1)
        for c in value_cells:
            raw_amounts[c.grid_col - offset] = c.text.replace(_STACK, " ")
        label = label.replace(_STACK, " ")
        # ★R158(2026-09-22) — 천단위 구분자가 마침표로 깨진 셀 복원. **이 경로도
        #   반드시 거쳐야 한다** — `extract_rows` 에만 넣었더니 SCE(이 그리드 경로)는
        #   복원이 안 돼 왜곡값이 그대로 남았다(실측: 엘에스일렉트릭 20260318001243
        #   별도 SCE '확정급여제도의 재측정요소' col=3 에 -6,105 가 잔존).
        #   R144/R153 의 교훈 — 같은 판정을 두 경로가 각자 하면 갈린다.
        # ★R159 — 원문 오타 교정을 복원보다 먼저(위 `extract_rows` 와 같은 순서).
        raw_amounts = apply_source_typo_fixes(raw_amounts, rcept_no)
        # R261 - same row-sum join as `extract_rows` (the SCE grid path must apply it too).
        raw_amounts = _join_split_leading_digit_by_row_sum(raw_amounts)
        raw_amounts = _repair_dot_grouped_cells(raw_amounts, label, no_dot_repair_cols)
        for idx, txt in enumerate(raw_amounts):
            amounts[idx] = parse_amount(txt, multiplier) if txt else None
        # ★R160 — 해결되지 않은 마침표 셀은 값을 버린다(결측). 이 경로도 반드시
        #   같이 적용해야 한다 — R158 때 한 경로만 고쳐 SCE 가 샌 전례가 있다.
        for _i in unresolved_dot_cell_indices(raw_amounts, label, decimal_cols):
            if _i < len(amounts):
                amounts[_i] = None

        out.append(RowData(
            account_name=label.lstrip(),
            amounts=amounts,
            raw_amounts=raw_amounts,
            header_hint=header_hint,
            row_order=row_order,
            indent_level=_detect_indent(label),
            raw_indent=_first_cell_indent(tr),
        ))
        row_order += 1
    return out


def note_table_retained(table, minimum: int = 1) -> bool:
    """Whether a note table survives the F1/D4 loader gate (2026-07-31) — the *only* real
    criterion. There is no unit-declared requirement any more: a note table is kept whenever
    it has at least `minimum` direct data row(s) with a comma amount (`_table_has_data_rows`).
    Column-level unit determination (value_won vs value_raw-only) is separate — see
    `note_column_units`. Audit tools (`layer2_forward_cells.py`, `layer2_note_drop_audit.py`,
    `layer2_note_heading_fix_verify.py`) must call this instead of reimplementing the gate —
    that reimplementation (`declared_unit(tb) is None`) is exactly the "old contract" bug this
    function exists to prevent from recurring (docs/plans/verification_tools_4_refresh_2026-08-09.md).
    """
    return _table_has_data_rows(table, minimum=minimum)


def note_column_units(table, note_col_labels: dict) -> "ColumnUnits":
    """Per-column unit determination for a note table — the exact code path `_emit_note_lines`
    uses to decide, column by column, whether a cell gets `value_won` (multiplier resolved) or
    stays `value_raw`-only (multiplier is None). Factored out so audit tools can reproduce the
    real "emit" split instead of guessing at it (F1, 2026-07-31 — units.py)."""
    own_decl = declaration_text(table, note=True)                                      # R513
    inherited = None if own_decl else inherited_declaration_text(table, note=True)
    return ColumnUnits.from_declaration(own_decl or inherited, note_col_labels,
                                        inherited=bool(inherited))


# R370 - foreign-currency amounts of the note cells go to a child table (fx_amounts.py); note_lines is
# not touched. Switch for the A/B.
_R370_NOTE_FX_AMOUNTS = True


def _emit_note_lines(
    root, *, emit, corp_code, rcept_no, report_fiscal_year, report_fiscal_period, emit_fx=None,
    body_table_ids=None, emit_mark=None, emit_prior_column=None, emit_current_term_table=None,
) -> None:
    """주석 섹션(연결/별도) 표를 tree 로 전사한다 — **본문과 동일 원칙**(충실전사·판단 없음).

    ★ 커버 범위(2026-07-31 F1 로 확대): **데이터행이 있는 주석 표는 전부** 전사한다.
    종전에는 '단위를 선언한 표'만 적재했다(미선언은 표째 보류). 전수 census 실측 결과 그
    보류가 다음을 통째로 버리고 있었다(`docs/qa/unit_declaration_census_2026-07-30.md`):
      · 비금액 단독 선언('(단위: 주)'·'(단위: %)')  2,871,937 셀 — 주식수·지분율 전량 부재
      · 금액을 선언했는데 못 읽은 표                2,626,779 셀 — 정규식 결함(F1 으로 해소)
      · 미선언 표 중 **데이터표**                  약 9,100,000 셀(주주현황·주당손익·외화환산)
    이제는 적재하되 **단위를 확정한 열만 value_won 을 채우고**, 나머지는 `value_raw`(셀 원문)
    로 남긴다 — 결측 > 오염 원칙은 표 단위에서 **열 단위**로 내려온 것이고, 원문은 잃지 않는다.
    열 귀속 규칙은 `fin2/extract/units.py` 참고.

    ★ 본문과의 차이 — **컬럼을 연도로 판단하지 않는다**. 주석 컬럼은 자산총계/부채총계 같은
    지표거나 만기구간·5개년·공정가치수준이라 '당기/전기'가 아니다. 따라서:
      · col_index = 위치(0,1,2,…) 그대로, context_fiscal_year = **NULL**(연도 주장 안 함).
      · period_kind = NULL. section_path = 주석 제목(로케이터).
    interim 누적컬럼 로직도 적용 안 함(주석엔 무의미)."""
    sec_tables = assign_note_tables_with_titles(root)
    if (not sec_tables and _legacy_notes._R416_LEGACY_NOTE_ZONES and body_table_ids is not None
            and report_fiscal_year >= _legacy_notes.R416_MIN_FY):
        # R416: an old-layout document has no note SECTION; its note zones are printed marker lines
        sec_tables = _legacy_notes.legacy_note_tables_with_titles(root, body_table_ids)
    current_no = functools.lru_cache(maxsize=None)(lambda: _filing_term_no(sec_tables))        # R464
    caption_current_no = functools.lru_cache(maxsize=None)(lambda: _filing_term_no(sec_tables, captions=True))     # R465
    for sec_kind, basis in ((SEC_CONSOL_NOTE, "consolidated"), (SEC_SEP_NOTE, "separate")):
        year_captions: list = []               # R481: (caption year, column labels) of the earlier tables of this section
        template_headers: list = []            # R536: (under a current caption, column labels) of the same tables
        for table_seq, (table, note_title) in enumerate(sec_tables.get(sec_kind, [])):
            # ★게이트 완화(사용자 결정 D4, 2026-07-31): 콤마 금액 행 **1 개**면 전사한다.
            #   기본값 2 는 '16. 결손금'(2셀)·'담보설정금액'(1셀)·'특수관계자 자금거래'(1셀)
            #   처럼 **작지만 진짜인 표**를 버렸다 — 전수 2,199,735 표 / 9,501,682 셀.
            #   표본 30건 원문 대조에서 표제표·stub 은 0 건이었다(`probe_data_row_gate.py`).
            #   1 이어도 콤마 금액 행을 최소 하나는 요구하므로 숫자 없는 표제표는 통과 못 한다.
            #   ⚠ 기본값은 2 로 **그대로 둔다** — 본문 제목표/데이터표 연결 판정 등 다른
            #     호출부의 동작을 바꾸지 않기 위해 주석 경로에서만 인자로 낮춘다.
            if not note_table_retained(table):
                continue
            # section_path = 관장 번호 주석 제목('27. 현금흐름표')이 우선 — 주석 정체성 로케이터.
            # 없으면 표 직전 설명 텍스트로 폴백. table_title 엔 지역 설명을 따로 남긴다.
            local_heading = _note_heading(table)
            heading = note_title or local_heading
            # ★열 헤더 복원(2026-07-29). 주석 열은 기간일 수도(당기/전기) 자산분류일 수도
            #   (토지/건물/기계) 있는데, 지금까지 col_label 을 안 채워 계층3 가 col_index 만으로
            #   추측해야 했다(유형자산 증감표를 기간축으로 오인하는 원인). SCE 에서 쓰던
            #   _build_col_labels 를 그대로 재사용한다 — 새 파싱 로직이 아니다.
            #   ★2026-08-07(R11/T2.3+T2.4): `_grid_header_split`을 **여기서 한 번만** 호출해
            #   헤더 라벨 사전(`_label_dict_from_header`)과 본문 행 산출(`_grid_body_rows`)이
            #   **반드시 같은 offset(LV′)**을 쓰도록 보장한다(T1.3 전제 — 따로 계산하면
            #   좌표계가 어긋날 위험). 물리 위치 기반이던 `extract_rows(keep_all_amount_cells=
            #   True)`는 이제 안 쓴다 — 본문 값도 진짜 grid_col로 산출한다(R11 결함 수정 본체).
            grid_rows, n_header, offset, width = _grid_header_split(table, note=True)
            # R417-c: a period banner row ('전기초' with blank amount cells) printed right under the column header is
            # a body row, not a header row - the header split cannot tell them apart (no amount follows either)
            if (n_header is not None and n_header >= 2 and _note_scope._R417C_ROLLOVER
                    and _note_scope._R417_BODY_PERIOD_BANNER
                    and _note_scope.header_tail_is_period_banner(grid_rows[n_header - 1])):
                n_header -= 1
            below_banner_labels = None          # R457: the column labels without a swallowed full-width '전기' row
            opening_banner = None               # R467: that row's word, in force until the first current banner
            blank_rows: list = []               # R476: rows left out for their blank label
            row_starts: list = []               # R495: (first row_order, grid cell texts) per source row
            if n_header is None:
                # 헤더 구간을 못 찾았다(데이터가 첫 행부터 시작 — 실전에서 드묾, `_table_has_
                # data_rows` 게이트를 통과한 표는 항상 어딘가에 콤마금액 행이 있으므로
                # n_header>=len(rows) 는 발생 안 함). col_label 없이도 값은 잃지 않는다(R6) —
                # 옛 `_build_col_labels`도 이 경우 {} 를 냈지만 그때도 `extract_rows`는
                # 독립적으로 계속 값을 뽑았다(그 동작 보존). 표 전체를 본문으로, offset=0.
                note_col_labels: dict[int, str] = {}
                decimal_cols = frozenset()                                          # R518
                note_rows = _grid_body_rows(table, grid_rows, 0, 0, multiplier=1,
                                            blank_first_label_fallback=True,
                                            blank_label_rows=blank_rows, row_starts=row_starts)
            else:
                note_col_labels = _label_dict_from_header(
                    grid_rows[:n_header], n_header, offset, width)
                _lead = _prior_lead_line(table) if _R419_CORNER_PRIOR_WORD else None
                _year = _caption_year(table)                                       # R481
                if not _lead:
                    _lead = _prior_year_caption(_year, note_col_labels, year_captions, grid_rows[n_header:], report_fiscal_year)
                year_captions.append((_year, dict(note_col_labels)))
                if (not _lead and _R440_PRIOR_CAPTION_LINE and note_col_labels
                        and (not _header_blocks_prior_caption(note_col_labels.values())
                             or _header_is_template(note_col_labels.values(), grid_rows[n_header:], template_headers,
                                                    report_fiscal_year, _lead_text(table)))):       # R536
                    _lead = _prior_caption_word(table)    # R440: '나. 전기' / '② 전분기' / '(전기)' ends the paragraph above
                    if not _lead and _R465_CAPTION_FISCAL_TERM:
                        _lead = _prior_caption_term(table, caption_current_no)     # R465: '② 제 50(전) 기 3분기'
                    if not _lead:                                                  # R477: '(2) 전기 중 … 변동내역은 다음과 같습니다.'
                        _lead = _prior_caption_sentence(table, grid_rows[n_header:], note_col_labels.values(), report_fiscal_year)
                template_headers.append((_names_current_caption(table), _template_header(note_col_labels.values())))     # R536
                if not _lead and _R419_CORNER_PRIOR_WORD and _R461_HEADERLESS_COLUMNS:
                    _lead = _corner_prior_word(grid_rows[:n_header], offset)     # R461 (a)
                if not _lead and _R461_CORNER_WORD_WITH_STUB_HEADERS:
                    _lead = _corner_word_with_stubs(grid_rows[:n_header], offset)  # R461 (b)
                if not _lead and _R464_CORNER_FISCAL_TERM:
                    _lead = _corner_term_word(grid_rows, n_header, offset, current_no)
                if _lead:                              # R419-b: '전기 (단위: 천원)' line right above the table
                    note_col_labels = _lead_column_labels(note_col_labels, _lead, width - offset)
                _own_rows = [r for r in grid_rows[:n_header] if not _note_scope.is_full_width_prior_banner(r, width)]
                if len(_own_rows) < n_header:
                    _own = _label_dict_from_header(_own_rows, n_header, offset, width)
                    below_banner_labels = {i: _own.get(i) for i in note_col_labels}
                decimal_cols = frozenset(i for i, lbl in note_col_labels.items() if is_decimal_price_label(lbl))     # R518
                # R293: no '.'-restoration in columns whose header says non-monetary (rates)
                nm_cols = frozenset(i for i, lbl in note_col_labels.items()
                                    if _units.column_is_non_money(lbl)
                                    or _units.column_is_interest_rate_group(lbl))     # R458
                note_rows = _grid_body_rows(table, grid_rows, n_header, offset, multiplier=1,
                                            no_dot_repair_cols=nm_cols, decimal_cols=decimal_cols,
                                            blank_first_label_fallback=True,
                                            blank_label_rows=blank_rows, row_starts=row_starts)
                if below_banner_labels is not None:
                    opening_banner = _note_scope.swallowed_prior_banner(grid_rows[:n_header], width, note_rows)  # R467
            if emit_current_term_table is not None and any(
                    _note_scope.is_current_term_banner_row(r) for r in grid_rows):           # R503
                emit_current_term_table((basis, table_seq))
            if emit_prior_column is not None:                                                  # R488
                for _col in _note_scope.prior_columns_under_current_header(note_col_labels):
                    emit_prior_column((basis, table_seq, _col))
            # ★단위는 표 단위가 아니라 **열 단위**로 정한다(F1, 2026-07-31 — units.py).
            #   선언이 없어도 전사는 계속한다: value_won 은 비고 value_raw 에 원문이 남는다.
            #   표 자신의 선언이 없으면 **앞선 '선언 전용 표'** 에서만 상속한다(D1) —
            #   상속 조건은 `inherited_declaration_text` docstring 참고(그 외엔 아무것도 안 줍는다).
            cu = note_column_units(table, note_col_labels)
            rate_group_cols = frozenset(i for i, lbl in note_col_labels.items()                 # R458
                                        if _units.column_is_interest_rate_group(lbl))
            cu.amount_cols = frozenset(                                                         # R473
                i for i, lbl in note_col_labels.items() if _units.column_mark_is_rate_word_only(lbl)
                and _units.cells_print_amounts(r.raw_amounts[i] for r in note_rows if i < len(r.raw_amounts)))
            rate_group_cols |= cu.amount_cols           # share counts, foreign currency and rate rows stay NULL there too
            maturity_year_cols = frozenset(                                                     # R531-b
                i for i, lbl in note_col_labels.items()
                if _units.column_prints_only_years(lbl, (r.raw_amounts[i] for r in note_rows if i < len(r.raw_amounts))))
            node_roles = _classify_positions(note_rows)
            banner: str | None = opening_banner  # R417: the period banner row above the current row
            balance_events = _note_scope.balance_block_events(                                  # R453
                [(id(r), *m) for r in note_rows
                 if (m := _note_scope.balance_mark(r.account_name, r.raw_amounts)) is not None])
            corner_texts = [r[0].text for r in grid_rows[:n_header or 0] if r]                 # R476
            if emit_mark is not None:                                                          # R495
                ends = [start for start, _ in row_starts[1:]] + [len(note_rows)]
                _cells = [cells for _, cells in row_starts]
                for i in {*_note_scope.period_cell_prior_rows(_cells), *_note_scope.period_pair_prior_rows(_cells),   # R517
                          *_note_scope.period_total_prior_rows(_cells)}:                       # R530
                    for _ro in range(row_starts[i][0], ends[i]):
                        emit_mark((basis, table_seq, _ro, _note_scope.PRIOR_CELL_ROW))
            if emit_mark is not None:                                                          # R471-c
                header_terms = []
                for cells in grid_rows[:n_header or 0]:
                    own = [c for c in cells if not c.inherited]
                    if len(own) > 1 and own[0].grid_col == 0:
                        header_terms.append((own[0].text, own[1].text))
                for _ro, _m in _note_scope.bare_term_grid_marks(
                        header_terms, [(r.row_order, r.account_name) for r in note_rows if r.row_order is not None]):
                    emit_mark((basis, table_seq, _ro, _m))
            blank_pair_rows = {row_starts[i][0] for i in                                        # R501
                               _note_scope.blank_prior_pair_rows([cells for _, cells in row_starts])}
            movement_opening = _note_scope.movement_opening_row(                                # R484
                [(id(r), r.account_name, r.raw_amounts) for r in note_rows if r.account_name])
            period_headers = {at: m for at, texts in blank_rows
                              if (m := _note_scope.repeated_period_header(None, texts)) is not None}
            for row in note_rows:
                if not row.account_name:
                    continue
                _ph = _note_scope.repeated_period_header(row.account_name, row.raw_amounts, corner_texts)
                if _ph is None:
                    _ph = period_headers.get(row.row_order)
                if _ph is not None:                                                            # R476
                    if emit_mark is not None and row.row_order is not None:
                        emit_mark((basis, table_seq, row.row_order, _ph))
                    if _ph != 1 and banner is not None and _note_scope.period_rank(banner) == 1:
                        banner = None
                if emit_mark is not None and row.row_order is not None:
                    _mk = _note_scope.row_marker(row.account_name)       # R411-d
                    if _mk is not None:
                        emit_mark((basis, table_seq, row.row_order, _mk))
                    elif _note_scope.closes_prior_block(row.account_name, row.raw_amounts):     # R452
                        emit_mark((basis, table_seq, row.row_order, _note_scope.BANNER_CLOSE_MARK))
                    _bal = _note_scope.balance_mark(row.account_name, row.raw_amounts)          # R453
                    if _bal is not None:
                        emit_mark((basis, table_seq, row.row_order, _bal))
                if balance_events.get(id(row)) in (_note_scope.BLOCK_CLOSE, _note_scope.BLOCK_ONLY_ROW):
                    # R453: the current part starts here, so a blank '전기초' / '전기말' row above no longer makes the
                    # columns prior (이원컴포텍 20141128001509 separate table 11: every current row was dropped)
                    # a current banner ('당분기') stays: it corrects a header that swallowed '전기' (신일전자 20241113000110)
                    if banner is not None and _note_scope.period_rank(banner) == 1:
                        banner = None
                elif (_cur := _note_scope.prior_ending_banner(row.account_name, row.raw_amounts)) is not None:
                    # R455: '<당기>' ends the '<전기>' banner above it (R462: '제 52(당) 기' the '제 51(전) 기' one)
                    banner = _note_scope.banner_after_bracketed_current(_cur, banner, note_col_labels.values())
                    continue                    # no amount in the row: nothing to emit either way
                elif (banner is not None and _note_scope.period_rank(banner) == 1
                      and (_cur := _note_scope.dash_current_marker(row.account_name, row.raw_amounts)) is not None):
                    # R480: '당반기 | - | - | -' ends the '전기' banner above it
                    banner = _note_scope.banner_after_bracketed_current(_cur, banner, note_col_labels.values())
                    continue                    # dashes only: nothing to emit
                elif id(row) == movement_opening:
                    continue                    # R484: the opening '전기말' of a movement table names no block
                elif (row.row_order in blank_pair_rows
                      and _note_scope.body_period_banner(row.account_name, row.raw_amounts) == 1):
                    continue                    # R501: the value-less prior row of a '당기말' / '전기말' pair names no block
                elif _note_scope.body_period_banner(row.account_name, row.raw_amounts) is not None:
                    banner = row.account_name
                    continue                    # a banner prints no amount: no row to emit either way
                # R457: a current banner row ends a full-width '전기' row above it, which is then no part of the column path
                own_labels = (below_banner_labels if below_banner_labels is not None and banner is not None
                              and _note_scope.body_period_banner(banner, ()) == 0 else note_col_labels)
                row_col_labels = ({i: _note_scope.banner_col_label(banner, l, own_labels.values())     # R469
                                   for i, l in own_labels.items()}
                                  if banner is not None else note_col_labels)
                # R290 — R160 (user decision 2026-10-12) for the notes: an unresolved '.' cell
                # ('6,193,584.95', '9,588,934.00', '125.605') is NOT read as a number but its ROW is
                # kept with value_won NULL and the printed text in value_raw. Only the body path
                # (`_unreadable_markers`) had it; here `amounts[i]` is None for such a cell and the
                # loop below dropped it without a trace (every foreign-currency amount column of the
                # 외화 노출 tables: 4.5k JPY cells and more).
                unreadable = {i for i in unresolved_dot_cell_indices(row.raw_amounts, row.account_name, decimal_cols)
                              if i < len(row.amounts)}
                for col_idx, amount in enumerate(row.amounts):
                    if _is_note_table_ref_column_label(note_col_labels.get(col_idx)):
                        continue                    # R297 - a note-number column, not amounts
                    # R291: a two-amount cell is not read as a number either, but its row is kept
                    is_unreadable = amount is None and (
                        col_idx in unreadable
                        or (col_idx < len(row.raw_amounts) and is_pair_amount_cell(row.raw_amounts[col_idx]))
                        # R414: a comma-broken amount ('32,75') is not read as a number, row kept
                        or (col_idx < len(row.raw_amounts)
                            and is_malformed_comma_amount_cell(row.raw_amounts[col_idx]))
                        # R444: a mixed cell (amount + other print) no reader turns into a value: row kept, print only
                        or (col_idx < len(row.raw_amounts) and is_mixed_amount_cell(row.raw_amounts[col_idx]))
                        # R449: starts with an amount, the rest is unreadable print: row kept, print only
                        or (col_idx < len(row.raw_amounts) and is_amount_first_cell(row.raw_amounts[col_idx]))
                        # R502: an ungrouped number with one bracket only: row kept, print only
                        or (col_idx < len(row.raw_amounts)
                            and is_unbalanced_ungrouped_cell(row.raw_amounts[col_idx]))
                        # R505: an ungrouped number broken by a line break / glued bracket / space: row kept, print only
                        or (col_idx < len(row.raw_amounts)
                            and is_broken_ungrouped_cell(row.raw_amounts[col_idx])))
                    raw = row.raw_amounts[col_idx] if col_idx < len(row.raw_amounts) else ""
                    fx_row = (cu.row_is_foreign_amount(row.account_name, col_idx)                # R514
                              and not _CELL_OWN_WON_RE.search(raw.strip()))
                    if emit_fx is not None and _R370_NOTE_FX_AMOUNTS:
                        for fx in extract_fx_cell(raw, label=row.account_name,
                                                  col_label=row_col_labels.get(col_idx),
                                                  declaration=cu.raw_decl, row_is_foreign=fx_row):
                            emit_fx(NoteFxRow(
                                corp_code=corp_code, rcept_no=rcept_no,
                                report_fiscal_year=report_fiscal_year,
                                report_fiscal_period=report_fiscal_period, basis=basis,
                                table_seq=table_seq, row_order=row.row_order, col_index=col_idx, fx=fx))
                    # R294: 'amount + foreign/symbol tail' cell - read the first line, keep the print
                    tail_first = (split_amount_with_tail(raw)
                                  if amount is None and not is_unreadable else None)
                    if amount is None and not is_unreadable and tail_first is None:
                        continue            # 원문에 숫자가 없는 칸 — 행을 만들지 않는다(종전과 동일)
                    own_unit = _units.row_label_own_unit(row.account_name)            # R302
                    share_row = (_units.row_label_is_share_count(row.account_name)    # R300
                                 or own_unit == "non_money"
                                 or (fx_row and tail_first is None)                   # R514
                                 or _units.row_label_is_tailed_share_count(row.account_name, row_col_labels.get(col_idx))  # R508
                                 or _units.cell_is_maturity_year(row_col_labels.get(col_idx), raw, col_idx in maturity_year_cols)  # R531
                                 or (col_idx in rate_group_cols                       # R458: a rate in such a column
                                     and not _CELL_OWN_WON_RE.search(raw.strip())
                                     and _units.cell_stays_non_money(row.account_name, raw)))
                    mult = None if is_unreadable or share_row else cu.multiplier(col_idx)
                    if own_unit == "won" and mult is not None:
                        mult = 1
                    if mult is not None and _units.row_label_is_eps(row.account_name):
                        mult = 1                                                   # R436
                    printed = parse_amount_decimal(tail_first, 1) if tail_first is not None else amount
                    if mult is not None and _units.unmarked_share_price(
                            row.account_name, row_col_labels.get(col_idx), printed, mult, note_col_labels.values()):
                        mult = 1                                                   # R448
                    if tail_first is not None and mult is not None and tail_has_own_unit(raw):
                        mult = 1                                                   # R294-g
                    if (_R439_NOTE_OWN_UNIT_CELL_WITHOUT_DECLARATION and mult is None
                            and not is_unreadable and not share_row and tail_first is None
                            and _CELL_OWN_WON_RE.search(raw.strip())):
                        mult = 1      # R439: the cell prints its own '원'/'원/주'; no table unit needed
                    unit_source = _units.SRC_NON_MONEY if share_row else cu.source(col_idx)
                    if mult is None and not is_unreadable and not share_row and tail_first is None:
                        won_row = cu.won_equivalent_unit(row.account_name, col_idx, raw)       # R497
                        if won_row is not None:
                            mult, unit_source = won_row
                    # 2026-12-06(사용자 결정): 소수 금액은 정확값을 value_exact 에 싣는다(R212).
                    exact = parse_amount_decimal(tail_first or raw, mult) if mult is not None else None
                    value = (int(exact.to_integral_value(rounding=ROUND_HALF_UP))
                             if exact is not None else None)   # = parse_amount 와 같은 반올림
                    emit(ReportLineRow(
                        corp_code=corp_code,
                        rcept_no=rcept_no,
                        report_fiscal_year=report_fiscal_year,
                        report_fiscal_period=report_fiscal_period,
                        statement="note",
                        basis=basis,
                        section_path=heading,           # 관장 번호 주석제목(정체성 로케이터)
                        label_raw=row.account_name,     # 원문 그대로
                        col_index=col_idx,              # 위치(연도 아님)
                        context_fiscal_year=None,       # ★ 연도 주장 안 함
                        period_kind=None,
                        is_cumulative=False,
                        value_won=value,
                        value_exact=fractional_or_none(exact),   # R212 — NULL 이면 value_won 이 정확값
                        # 단위를 확정한 열만 원문 문자열을 버린다(값으로 복원 가능).
                        # 확정 못 한 열은 **원문을 남긴다** — 그것이 NULL 을 정보손실이
                        # 아니게 만드는 유일한 장치다(units.py docstring 참고).
                        value_raw=(None if value is not None and tail_first is None
                                   else (raw.strip()[:64] or None)),
                        adecimal=(0 if _R299_NOTE_OWN_WON_ADECIMAL and mult is not None
                                  and _CELL_OWN_WON_RE.search((tail_first or raw).strip())
                                  else _adecimal_from_unit(mult) if mult is not None else None),
                        unit_source=unit_source,
                        # ★ source_ref / context_raw 는 저장하지 않는다(2026-07-28).
                        #   각각 f"note:{basis}/{label_raw[:80]}" · f"note:{basis}:c{col_index}" 로
                        #   **같은 행의 basis·label_raw·col_index 에서 100% 복원**되는 파생 문자열이라
                        #   정보를 하나도 더하지 않으면서 2.16억 행 기준 약 11.7GB(행당 54B)를 먹었다.
                        #   NULL 은 널비트맵 1비트만 쓰므로 그대로 절감된다.
                        #   (본문 report_lines 경로는 무변경 — 주석 경로만 해당)
                        source_ref=None,
                        context_raw=None,
                        row_order=row.row_order,
                        depth=row.raw_indent,
                        node_role=node_roles.get(id(row)),
                        table_seq=table_seq,
                        table_title=local_heading,   # 표 직전 지역 설명(번호제목은 section_path)
                        col_label=row_col_labels.get(col_idx),  # 열 정체(당기/전기 · 자산분류)
                        # 헤더 규칙에 걸린 행이라는 **관찰**(판단 아님). 계층3 가 표별로 판단한다.
                        header_hint=row.header_hint,
                        # 표 단위 메타(F3) — 행에는 안 들어가고 report_tables 로 모인다.
                        unit_decl_raw=cu.raw_decl,
                        unit_kind=cu.kind,
                        unit_inherited=cu.inherited,
                    ))


# R299 - a note cell that prints its own won suffix ('3,265,007,000원') is read without the table
# multiplier (R149), so its adecimal says won too (the same as R285 does for the statements)
_R299_NOTE_OWN_WON_ADECIMAL = True
_R439_NOTE_OWN_UNIT_CELL_WITHOUT_DECLARATION = True   # R439 (2026-12-20)

_NOTE_REF_COLUMN_LABELS = frozenset(["주석", "주석번호", "주기"])


def _is_note_ref_column_label(label: str | None) -> bool:
    """R249 — header text of the note-reference column (spaces inside are layout padding)."""
    return bool(label) and label.replace(" ", "").replace("\u3000", "") in _NOTE_REF_COLUMN_LABELS


# R297 - the same for the note tables: the column label is the header path ('(단위: 천원)>관련주석'), so the
#   note-reference column is recognised by its LAST header segment. Its cells ('22,23', '4,5') are note numbers;
#   the comma-stripped digits (2223) used to be loaded as amounts.
_R297_NOTE_TABLE_REF_COLUMN = True
_NOTE_TABLE_REF_COLUMN_LABELS = _NOTE_REF_COLUMN_LABELS | {"관련주석"}


def _is_note_table_ref_column_label(label: str | None) -> bool:
    if not (_R297_NOTE_TABLE_REF_COLUMN and label):
        return False
    return label.split(">")[-1].replace(" ", "").replace("\u3000", "") in _NOTE_TABLE_REF_COLUMN_LABELS


def _emit_sce_lines(
    section_code: str,
    tables_with_unit: list[tuple],
    *,
    emit,
    corp_code: str,
    rcept_no: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
    doc_default_unit: tuple = (None, None),
    section_unit_cache: dict | None = None,
) -> None:
    """자본변동표(SCE)를 전사한다 — **본문/주석과 컬럼 규약이 다르다**.

    SCE 는 '행=변동사유, 열=자본 구성요소'인 행렬이다:

                       자본금  자본잉여금  이익잉여금  비지배지분   총계
        2023.01.01(기초)   X       X         X         X        X
          당기순이익         -       -         X         X        X
          배당              -       -        (X)       (X)      (X)
        2023.12.31(기말)   X       X         X         X        X

    그래서 본문 규약(col_index=0 당기/1 전기 …, ctx_fy=report_fy-col_idx)을 쓰면
    **자본잉여금 열이 '전기 데이터'로 둔갑**한다. 주석 슬라이스와 같은 규약을 쓴다:
      · col_index = 위치, context_fiscal_year = NULL, period_kind = NULL
      · 열 정체는 `col_label`(헤더 그리드 복원)로 별도 기록 — `_build_col_labels` 참고
    또 당기/전기 블록이 **세로로 두 번** 쌓이는데 그 구분도 판단하지 않는다. 기초/기말 행의
    라벨이 날짜("2023.01.01 (기초자본)")로 남으므로 계층3 이 읽는다.

    ★ `allow_date_label=True` 필수: 기본 경로는 날짜 라벨 행을 기간 헤더로 보고 드롭하는데,
      SCE 에서는 그게 기초/기말 잔액 행이다(실측 2,519행/250보고서 유실).

    ★2026-08-08(R11/T2.5) — 본문 행 산출을 `_grid_body_rows`(주석과 공용, T2.4)로 교체.
      SCE 도 note 와 **같은 구조적 결함**을 갖고 있었다(T1.4 실측, 400필링·741표·69,033값
      중 15.68%의 행에서 값이 밀림 — 비중이 note(11.48%)보다 오히려 크다). 옛 `preserve_
      col_positions=True`는 "필터링(비숫자 셀 제거)된 위치를 보존"하는 근사였는데, ROWSPAN
      이어짐 행은 애초에 그 필터링 전 물리 셀 수 자체가 원문 열 개수보다 줄어 근사가
      깨진다 — `_grid_body_rows`가 쓰는 **진짜 grid_col** 은 이 근사가 필요 없다(그래서
      `preserve_col_positions` 인자 자체를 없앴다). `multiplier=unit`(표 전체 단일 배수 —
      SCE 는 주석과 달리 열별 단위 판정을 안 한다)·`allow_date_label=True`·
      `keep_header_rows=False`(옛 SCE 기본 — 헤더 패턴 행은 버림, 주석과 다른 점)로 호출.
    """
    if section_unit_cache is None:
        section_unit_cache = {}
    basis, _ = _SECTION_META[section_code]
    tables = [t for t, _, _ in tables_with_unit]
    # ★같은 표 객체가 tables 에 두 번 담기는 경우가 있다(섹션 감지가 같은 TABLE 중복 수집).
    #   dict 인 doc_seq 는 마지막 인덱스로 덮이는데 아래 루프는 그 표를 **두 번 순회**해,
    #   같은 키(table_seq·row_order·col_index)에 **같은 값 행이 두 벌** 쌓였다 — 전수 실측
    #   report_lines 중복 키 1,076,974 그룹의 정체(2026-07-30). dict 는 삽입 순서를
    #   보존하므로 문서 순서를 유지한 채 중복만 제거한다.
    tables = list(dict.fromkeys(tables))
    doc_seq = {id(t): i for i, t in enumerate(tables)}
    prev_sce_labels = None   # R265 - (grid width, col_labels) of the last headed SCE table.

    for table in tables:
        # R240 — the same table can be listed twice with different units (title-table branch and
        # the table's own heading); the first entry used to win even when the table's own
        # declaration said otherwise (IBK 20160816001912: 백만원 table read as 원).
        units_listed = [u for t, u, _ in tables_with_unit if t is table]
        unit = units_listed[0] if units_listed else None
        if len(set(units_listed)) > 1:
            own = declared_unit(table)
            if own in units_listed:
                unit = own
        fx_source, fx_currency, fx_decl = None, None, None
        # R169 — R132/R169 overrides were applied to BS/IS/CF only, so SCE in those filings
        # kept the ×10⁶ value. Same override, same place in the unit resolution order.
        override = _unit_override(rcept_no, section_code)
        if override is not None:
            unit, fx_source, fx_decl = override
        if unit is None:
            # 본문 경로와 같은 규약 — 외화 표시 표는 버리지 않고 표시통화 그대로 담는다
            # (2026-08-05). 자본변동표도 같은 선언을 공유한다(아남전자 SCE_C/SCE_S).
            cu = ColumnUnits.from_declaration(
                declaration_text(table) or inherited_declaration_text(table))
            if cu.kind == FX_ONLY:
                unit, fx_source, fx_currency, fx_decl = (
                    cu.fx_mult, SRC_FX, cu.currency, cu.raw_decl)
            else:
                # R67(2026-09-03) — 위 _emit_section_lines 의 같은 분기와 동일한 근거
                # (`_pick_fallback_unit`: 배수가 더 작은 쪽을 신뢰).
                unit, fx_decl, fx_source = _pick_fallback_unit(
                    table, section_unit_cache, doc_default_unit)
                if unit is None:
                    logger.debug(f"[report_lines/SCE] 단위 미선언 → 스킵(보류): {rcept_no} {section_code}")
                    continue
        table_seq = doc_seq[id(table)]
        table_title = _note_heading(table)
        # ★2026-08-08(R11/T2.5): `_grid_header_split`을 **여기서 한 번만** 호출해 헤더 라벨
        #   사전(`_label_dict_from_header`)과 본문 행 산출(`_grid_body_rows`)이 반드시 같은
        #   offset(LV′)을 쓰도록 한다(T1.3 전제 — T2.3/T2.4와 동일 패턴, `_build_col_labels`
        #   를 그대로 호출해도 결과는 같지만 두 번 그리드를 만들지 않도록 여기서 공유한다).
        grid_rows, n_header, offset, width = _grid_header_split(table, use_header_span=True)
        if (table.get("data-r265") == "1" and prev_sce_labels is not None
                and prev_sce_labels[0] == width):
            # R265 - headerless continuation: every row is a body row, labels come from the previous table.
            col_labels = dict(prev_sce_labels[1])
            rows = _grid_body_rows(table, grid_rows, 0, prev_sce_labels[2], multiplier=unit,
                                   allow_date_label=True, keep_header_rows=False,
                                   rcept_no=rcept_no, continuation_own_label=True)
        elif n_header is None:
            # 헤더 구간을 못 찾음(실전에서 드묾) — col_label 없이도 값은 잃지 않는다(R6).
            col_labels: dict[int, str] = {}
            rows = _grid_body_rows(table, grid_rows, 0, 0, multiplier=unit,
                                   allow_date_label=True, keep_header_rows=False,
                                   rcept_no=rcept_no, continuation_own_label=True)
        else:
            col_labels = _label_dict_from_header(grid_rows[:n_header], n_header, offset, width)
            prev_sce_labels = (width, col_labels, offset)
            rows = _grid_body_rows(table, grid_rows, n_header, offset, multiplier=unit,
                                   allow_date_label=True, keep_header_rows=False,
                                   rcept_no=rcept_no, continuation_own_label=True)
        adecimal = _adecimal_from_unit(unit)
        section_paths = _assign_section_paths(rows, "SCE")
        node_roles = _classify_positions(rows)

        for row in rows:
            # R382 - a SCE row whose label cell is blank but that prints amounts (an unlabeled
            # subtotal row) is a printed row: keep it with label_raw '' (R280 did this for the
            # BS/IS/CF body tables). No name is guessed. Rows without any amount emit nothing.
            if not row.account_name and not _R382_SCE_BLANK_LABEL_ROWS:
                continue
            # R160 (2026-10-12): an unresolved '.'-broken cell stays as a row with a NULL value
            # and its printed text (value_raw) — R0-1 4항. SCE columns are fixed positions.
            unreadable = {i: (row.raw_amounts[i] or "").strip()[:64]
                          for i in unresolved_dot_cell_indices(row.raw_amounts, row.account_name)
                          if i < len(row.amounts) and row.amounts[i] is None}
            for col_idx, amount in enumerate(row.amounts):
                if amount is None and col_idx not in unreadable:
                    continue
                # R249 — a column headed 주석 holds note numbers (`8`), not amounts.
                if _is_note_ref_column_label(col_labels.get(col_idx)):
                    continue
                emit(ReportLineRow(
                    corp_code=corp_code,
                    rcept_no=rcept_no,
                    report_fiscal_year=report_fiscal_year,
                    report_fiscal_period=report_fiscal_period,
                    statement="SCE",
                    basis=basis,
                    section_path=section_paths.get(id(row)),
                    label_raw=row.account_name,
                    col_index=col_idx,                 # 위치(연도 아님)
                    col_label=col_labels.get(col_idx),  # 자본 구성요소
                    context_fiscal_year=None,          # ★ 연도 주장 안 함
                    period_kind=None,                  # instant/duration 이 행마다 다름
                    is_cumulative=False,
                    value_won=amount,
                    value_raw=unreadable.get(col_idx) if amount is None else None,
                    adecimal=adecimal,
                    unit_source=fx_source or "declared",
                    source_ref=f"{section_code}/{row.account_name[:80]}"[:180],
                    context_raw=f"sce:{basis}:c{col_idx}",
                    row_order=row.row_order,
                    depth=row.raw_indent,
                    node_role=node_roles.get(id(row)),
                    table_seq=table_seq,
                    table_title=table_title,
                    currency=fx_currency, unit_decl_raw=fx_decl,
                ))


def extract_report_lines(
    file_path: str | Path,
    *,
    rcept_no: str,
    corp_code: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
    include_notes: bool = False,
    prior_balances: dict | None = None,
    prior_income: dict | None = None,
) -> list[ReportLineRow]:
    """계층2 추출 진입점 — 필링의 회계연도로 R278-b(두 조각 공백 천단위, FY2014+)를 켜고 `_extract_report_lines_impl` 을 부른다."""
    with _r278b_scope(report_fiscal_year):
        return _extract_report_lines_impl(
            file_path, rcept_no=rcept_no, corp_code=corp_code, report_fiscal_year=report_fiscal_year,
            report_fiscal_period=report_fiscal_period, include_notes=include_notes,
            prior_balances=prior_balances, prior_income=prior_income)


def _extract_report_lines_impl(
    file_path: str | Path,
    *,
    rcept_no: str,
    corp_code: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
    include_notes: bool = False,
    prior_balances: dict | None = None,
    prior_income: dict | None = None,
) -> list[ReportLineRow]:
    """계층2 추출 진입점. 본문(BS/IS/CF) 을 tree 로 전사. `include_notes=True` 면 주석 표도.

    text.py 와 달리 **dedup/충돌보류가 없다** — 같은 라벨이 다른 위치에 여러 번 나와도
    (금융업 이중섹션 등) 전부 개별 행으로 보존한다. canonical 이 없으니 애초에 "합쳐야 할
    이유"가 없다(합산 판단은 계층3 몫).

    include_notes 기본 False(본문 먼저·주석 다음, 계획 단계화). 주석은 표 수가 많아(96%)
    볼륨이 크므로 명시적으로 켠다. 주석 커버 범위·컬럼 처리는 `_emit_note_lines` 참고.

    `prior_balances`(R187 2단계): 적재 쪽이 `sce_dated_anchors.load_prior_balances()` 로 읽어
    넘기는 직전 사업보고서 BS 잔액. 추출기는 DB 를 모른 채로 둔다. None 이면 필링 내부 증거만 쓴다.
    `prior_income`(R189-b): 같은 방식으로 넘기는 이전 보고서 IS(연간·누적) 금액, 키=(기간 시작, 끝).
    둘 다 `sce_dated_anchors.load_prior_evidence()` 가 한 번에 읽는다.
    """
    root = _parse_xml_file(Path(file_path))
    if root is None:
        logger.warning(f"[report_lines] XML 루트 없음: {file_path}")
        return []

    fin_type = _detect_fin_type(root, file_path=file_path)
    lines: list[ReportLineRow] = ReportLineList()      # R370: a list that also carries .note_fx

    # include_sce=True — 계층2 는 자본변동표도 전사한다(fact_v2 는 기본값 False 로 계속 배제).
    # pre-2015(≤2010) 라우팅 — 섹션 코드 단위 병합(위 헬퍼 docstring). 2015+ 소비 경로
    # (`_detect_body_statement_tables`)는 이 분기 밖에서 무변경으로 그대로 쓴다.
    squished_bs: dict[str, tuple[int, "object"]] = {}
    if report_fiscal_year <= _PRE2015_ROUTING_MAX_FY:
        groups = _detect_pre2015_body_statement_tables_merged(root, fin_type)
        # (A-3, 2026-09-05) 통짜-셀 BS 표 — 정상 경로(위 groups)가 못 채운 BS_S/BS_C 만
        # total_assets 단일값으로 보충 시도(완전히 추가적, 정상 표가 있으면 아예 안 씀).
        # 설계: docs/plans/category_c_a3_squished_cell_bs_total_assets_design_2026-09-05.md
        squished_bs = {
            code: v for code, v in detect_squished_bs_total_assets(root, fin_type).items()
            if code not in groups
        }
    else:
        groups = _detect_body_statement_tables(root, fin_type, include_sce=True)
        if not groups:
            # ★신규(2026-09-12 설계 §2) — report_fiscal_year 오판정으로 실제론 pre-2015
            #   서식인 문서가 여기로 잘못 라우팅되면 신경로가 표를 하나도 못 찾는다(실측:
            #   진원생명과학 20220908000421 — 정정본이 원본 접수 16년 뒤라 fiscal_year가
            #   2022로 잘못 계산됨, `docs/plans/era_routing_fallback_and_fiscal_year_
            #   correction_parsing_design_2026-09-12.md` §1 로 근본 원인은 별도 수정).
            #   **완전히 빈 경우에만** 반대 방향(pre-2015 탐지기)으로 재시도한다 — pre-2015→
            #   2015+ 방향과 달리 이 방향은 아직 전수 실측이 없어 부분 병합(섹션코드 단위
            #   상시 setdefault)까지는 가지 않는다(보수적 시작, 위 설계문서 §2).
            groups = _merge_missing_codes(
                groups, lambda: detect_pre2015_body_statement_tables(
                    root, fin_type, include_sce=True))
            if groups:
                logger.warning(
                    f"[report_lines] {rcept_no}: fiscal_year={report_fiscal_year} 로 2015+ "
                    f"라우팅했으나 0행 — pre-2015 폴백으로 {len(groups)}개 섹션 복구. "
                    f"fiscal_year 메타데이터 오판정 의심, 확인 필요.")
        if rcept_no in _MANUAL_NO_CONSOLIDATED_FS_RCEPTS:
            # R121 — 연결(_C) 섹션 코드를 통째로 배제(위 상수 docstring 근거). 물리적
            # 표는 있지만 그 값이 이 필링 자신의 당기/전기 것이 아니라 옛 시절 데이터라
            # 재배정할 근거가 없다(사용자 확인, 짐작 금지).
            groups = {code: v for code, v in groups.items() if not code.endswith("_C")}
        # R245 — a later table that follows a marker naming another legal entity (merger report:
        # absorbed company / SPAC) is that entity's statement, not the filer's.
        groups, other_entity = drop_other_entity_tables(root, groups)
        if other_entity:
            logger.debug(f"[report_lines] R245 타 법인 표 {len(other_entity)}개 제외 ({rcept_no}): "
                         f"{other_entity}")
    # 문서 전체 기본 단위는 **로컬 선언이 없는 표가 실제로 있을 때만** 찾는다(비용 절감 —
    # 대다수 문서는 표마다 선언이 있어 이 스캔이 불필요하다). `_detect_body_statement_tables`
    # 가 이미 붙여준 표 단위 unit 이 하나라도 None 이면 후보. squished_bs 는 로컬 선언이
    # 없으면 폴백 없이 스킵하므로(위 §A-3 안전장치) 여기 후보에 안 넣는다.
    needs_doc_default = any(u is None for tws in groups.values() for _, u, _ in tws)
    doc_default_unit = document_default_unit(root) if needs_doc_default else (None, None)
    # R67(2026-09-03) — 파일(=문서) 하나 수명의 캐시. `nearest_section_default_unit()`이
    # SECTION-2(id) 당 한 번만 스캔하도록 여러 statement 그룹 호출에 공유한다.
    section_unit_cache: dict = {}
    for code, tables_with_unit in groups.items():
        emitter = _emit_sce_lines if code.startswith("SCE") else _emit_section_lines
        emitter(
            code, tables_with_unit, emit=lines.append,
            corp_code=corp_code, rcept_no=rcept_no,
            report_fiscal_year=report_fiscal_year,
            report_fiscal_period=report_fiscal_period,
            doc_default_unit=doc_default_unit,
            section_unit_cache=section_unit_cache,
        )

    for code, (raw_value, unit_hint_table) in squished_bs.items():
        # ★2026-09-05(실측 발견, 손오공 20050331001512·코데즈컴바인 20060814001461·
        # KTcs 20060515002002) — 이 표들의 로컬 단위선언이 "(단위 : )"처럼 원문 자체가
        # 비어있어 declared_unit 이 None 이 되고, section_def/doc_default 폴백이 이
        # 문서의 **다른 곳**(요약재무정보 등)에서 찾은 단위(예 백만원)를 잘못 물려받아
        # 값이 10³~10⁶배 뻥튀기됐다(실측 확정 — 인접기간 대비 이상값). 정상 표(§_pick_
        # fallback_unit)는 "같은 SECTION-2 안 다른 표"를 신뢰할 근거(적어도 국지성)가
        # 있지만, 이 통짜-셀 폴백은 검증 표본이 좁아 그 신뢰를 아직 못 준다 — **로컬
        # 선언이 없으면 폴백을 시도하지 않고 조용히 포기한다**(드라이런 실측: 656건 중
        # 7건만 로컬 선언이 없었음 — 손실은 작고, 이 위험군 전체를 원천 차단).
        unit = declared_unit(unit_hint_table)
        if unit is None:
            logger.debug(f"[report_lines] 통짜-셀 total_assets 로컬 단위 미선언 → "
                         f"폴백 없이 스킵(안전 우선): {rcept_no} {code}")
            continue
        basis, period_kind = _SECTION_META[code]
        lines.append(ReportLineRow(
            corp_code=corp_code, rcept_no=rcept_no,
            report_fiscal_year=report_fiscal_year, report_fiscal_period=report_fiscal_period,
            statement="BS", basis=basis,
            label_raw="자산총계", col_index=0, context_fiscal_year=report_fiscal_year,
            period_kind=period_kind, is_cumulative=False,
            value_won=raw_value * unit, adecimal=_adecimal_from_unit(unit),
            unit_source=SRC_SQUISHED_TOTAL, source_ref=None, context_raw=None,
            table_seq=0, node_role="F",
        ))

    if not groups and not squished_bs:
        logger.debug(f"[report_lines] 본문 섹션 없음 → 빈 결과(보류): {rcept_no} "
                     f"fy{report_fiscal_year} {report_fiscal_period}")

    if include_notes:
        _emit_note_lines(
            root, emit=lines.append, corp_code=corp_code, rcept_no=rcept_no,
            report_fiscal_year=report_fiscal_year, report_fiscal_period=report_fiscal_period,
            emit_fx=lines.note_fx.append, emit_mark=lines.note_row_marks.append,
            emit_prior_column=lines.note_prior_columns.add,
            emit_current_term_table=lines.note_current_term_tables.add,
            body_table_ids={id(t) for tws in groups.values() for t, _u, _k in tws},
        )
        # R411: current-period cells and non-policy notes only (reading scope, no value change)
        n_scoped = scope_extracted_lines(lines)
        if n_scoped:
            logger.debug(f"[report_lines] R411 note scope: {n_scoped} rows not loaded ({rcept_no})")

    # 버그#2(dividends_paid 부호) 수정 — 원문에 이미 있는 인라인 XBRL(Track A) 사실로
    # CF 텍스트추출 부호를 보정. docs/plans/gate_b_bug2_xbrl_inline_overlay_design_2026-08-13.md.
    checkpoint("_base", lines)

    # R232(2026-10-11) — CF "현금유출액" sections printed as magnitudes get their sign, when the
    # section's own identities prove the convention. Before R18: R18 then sees signed values.
    outflow_fixes = repair_cf_outflow_section_signs(lines) if repair_on("R232_cf_outflow_sign") else []
    checkpoint("R232_cf_outflow_sign", lines)
    if outflow_fixes:
        logger.debug(f"[report_lines] R232 CF 유출 구간 부호: {len(outflow_fixes)}셀 ({rcept_no})")

    n_overlay = (overlay_dividends_paid_sign(lines, file_path, report_fiscal_year)
                 if repair_on("R18_dividends_overlay") else 0)
    checkpoint("R18_dividends_overlay", lines)
    if n_overlay:
        logger.debug(f"[report_lines] inline XBRL overlay 적용: {n_overlay}건 ({rcept_no})")

    # 버그①(당기 3개월 미공시 시 전기 3개월 컬럼 오채택) 수정 — 같은 원리로 원문
    # 인라인 XBRL(Track A) 사실로 IS 텍스트추출 tax_expense 값을 보정.
    # docs/plans/d_category_col_misselect_ni_label_dup_design_2026-08-23.md §1.
    n_tax_overlay = (overlay_tax_expense_value(lines, file_path, report_fiscal_year)
                     if repair_on("tax_overlay") else 0)
    checkpoint("tax_overlay", lines)
    if n_tax_overlay:
        logger.debug(f"[report_lines] tax_expense inline XBRL overlay 적용: "
                     f"{n_tax_overlay}건 ({rcept_no})")

    # R183(2026-09-26) — SCE source defects (wrong-block row, duplicated row, typo cell)
    # listed per rcept and re-proved by the table's own identities. Runs BEFORE the sign
    # repair chain: a misplaced/spurious row is what keeps that chain from closing.
    sce_dropped = (apply_source_defect_fixes(lines, rcept_no)
                   if repair_on("R183_source_defects") else [])
    checkpoint("R183_source_defects", lines)

    # R162(2026-09-22) — SCE 표 원문에서 빠진 음수 괄호를 복원. ★반드시 **맨 마지막**에
    # 돈다: 부호 방향을 BS/IS 값으로 확정하므로(앵커) 위 overlay 들이 BS/IS 를 손본 뒤의
    # 최종값을 봐야 한다. SCE 만 바꾸고 BS/IS/CF 는 읽기만 한다.
    sce_fixes = (repair_sce_sign_loss(lines, prior_balances, prior_income)
                 if repair_on("R162_sign_loss") else [])
    checkpoint("R162_sign_loss", lines)
    if sce_fixes:
        logger.debug(f"[report_lines] R162 SCE 부호 복원: {len(sce_fixes)}셀 "
                     f"({rcept_no})")

    # R162-d 원리의 개별 확정(2026-09-22/23) — 일반 알고리즘이 앵커 부재로 손대지
    # 못하는 셀 중, 사용자가 개별 승인한 것만 rcept 예외목록으로 뒤집는다.
    manual_sign_fixes = (apply_manual_sign_fixes(lines, rcept_no)
                         if repair_on("R162_manual") else [])
    checkpoint("R162_manual", lines)
    if manual_sign_fixes:
        logger.debug(f"[report_lines] R162-manual SCE 부호 수동확정: "
                     f"{len(manual_sign_fixes)}셀 ({rcept_no})")

    # R162-d(2026-09-25, 사용자 결정: 이중증거 셀만) — SCE 행 내부 열 항등식(구성요소 합 =
    # 그룹 합계, 지배기업 합계 + 비지배 = 자본 합계)으로 빠진 음수 괄호를 복원한다.
    # R162 의 열 롤포워드가 먼저 확정해 둔 값을 이 행의 다른 항등식이 물려받을 수 있게
    # 반드시 R162 뒤에 돈다. `fin2/extract/sce_sign_repair.py` 모듈 docstring 참고.
    row_identity_fixes = (repair_sce_row_identity(lines, prior_balances)
                          if repair_on("R162d_row_identity") else [])
    if row_identity_fixes:
        logger.debug(f"[report_lines] R162-d SCE 행 항등식 부호 복원: "
                     f"{len(row_identity_fixes)}셀 ({rcept_no})")

    # R162-e2(2026-09-30) — 행 항등식이 셀을 뒤집으면 그 열 블록이 단일 양수 셀 하나만 남기고
    # 닫히는 경우가 생긴다. 열 롤포워드 풀이는 이미 지나갔으므로 R162-d 가 바꾼 필링에 한해 한 번 더 돈다.
    if row_identity_fixes:
        rerun_fixes = rerun_sign_loss_after_row_identity(lines, prior_balances, prior_income)
        if rerun_fixes:
            logger.debug(f"[report_lines] R162-e2 SCE 부호 복원 재실행: {len(rerun_fixes)}셀 ({rcept_no})")
    checkpoint("R162d_row_identity", lines)

    # R163(2026-09-22) — R162 의 자매. CF 현금 조정 구간(기초+순증감+환율효과=기말)이
    # 깨진 열에서 단일 셀 부호를 복원한다. 캠페인 이슈#29.
    cf_fixes = repair_cf_cash_sign_loss(lines) if repair_on("R163_cf_cash") else []
    checkpoint("R163_cf_cash", lines)
    if cf_fixes:
        logger.debug(f"[report_lines] R163 CF 현금 부호 복원: {len(cf_fixes)}셀 "
                     f"({rcept_no})")

    # R188(2026-09-27) — 잔액 셀 하나로 열 롤포워드와 행 항등식이 둘 다 1,000원 이내로
    # 닫히면 부호를 복원한다(원 단위 반올림으로 정확히 닫히지 않는 표). R162…R185 뒤에 돈다.
    tolerance_fixes = (repair_sce_balance_tolerance(lines, prior_balances)
                       if repair_on("R188_balance_tolerance") else [])
    checkpoint("R188_balance_tolerance", lines)
    if tolerance_fixes:
        logger.debug(f"[report_lines] R188 SCE 잔액 허용오차 복원: {len(tolerance_fixes)}셀 "
                     f"({rcept_no})")

    # R189(2026-09-27) — 체인 뒤에도 깨진 행 항등식을 유일한 최소 양수 셀 조합으로 닫는다.
    # 각 셀은 자기 열 롤포워드 잔차를 줄여야 한다(형제 합계 열 미수정 해소).
    sibling_fixes = (repair_sce_sibling_cells(lines, prior_balances, prior_income)
                     if repair_on("R189_sibling_cells") else [])
    checkpoint("R189_sibling_cells", lines)
    if sibling_fixes:
        logger.debug(f"[report_lines] R189 SCE 형제 셀 복원: {len(sibling_fixes)}셀 ({rcept_no})")

    # R190-d(2026-09-27) — a balance cell equal in magnitude to its dated BS balance (R187
    # anchor, equity totals agreeing) takes the BS sign even if its block does not close.
    dated_fixes = (apply_dated_balance_signs(lines, prior_balances)
                   if repair_on("R190d_dated_balance") else [])
    checkpoint("R190d_dated_balance", lines)
    if dated_fixes:
        logger.debug(f"[report_lines] R190-d SCE 잔액 BS 부호: {len(dated_fixes)}셀 ({rcept_no})")

    # R206 (2026-10-02, user decision) — uncertain cells of the 22 R192-excluded filings are loaded as printed.
    # Runs after the whole sign chain, so it only undoes what the chain decided for exactly those cells.
    apply_as_printed_cells(lines, rcept_no)

    # R183 post-check: a dropped row stays dropped only if its block now closes.
    verify_row_drops(lines, sce_dropped)
    checkpoint("R183_source_defects", lines)

    return lines


# 열이 **기간축**인 statement — 여기서만 col_index 가 '몇 기 전'을 뜻한다
# (`_row_to_line`: context_fiscal_year = report_fiscal_year - col_index).
#   · SCE  : 열 = 자본 구성요소(자본금·이익잉여금…), context_fiscal_year=NULL
#   · note : 열 = 위치(자산분류·만기구간·공정가치수준), context_fiscal_year=NULL
# 그래서 아래 규칙을 SCE/note 에 적용하면 기간이 아닌 실데이터가 삭제된다(SCE 1,555만 행).
# R411-b (2026-12-05): APPR (statement of appropriation of retained earnings) is a current/prior comparison
# statement like BS/IS/CF: its col_index 1 carries the prior year (context_fiscal_year = report year - 1 on
# all 395,736 such rows). It joins the current-period-only rule. SCE is a different axis (col_index = equity
# component), so it stays out.
_PERIOD_AXIS_STATEMENTS = frozenset({"BS", "IS", "CF", "APPR"})


def _is_loadable(line: ReportLineRow) -> bool:
    """적재 대상인가 — **당기(col_index=0)만 DB 로 옮긴다**(사용자 결정 2026-07-30).

    이전 기간(전기=col1·전전기=col2)은 **그 기간의 보고서에서** 온다. 상장 후 첫 보고서도
    예외 없이 같은 규칙을 적용한다(그 기업의 상장 이전 기간은 DB 에 존재하지 않는다).
    나중 보고서의 비교컬럼을 쓰면 재작성 값이 원 보고서 값을 덮게 되는데, 그러지 않는다.

    ★추출 단계가 아니라 **적재 단계**에서 걸러야 한다 — `detect_anomalies` 는 추출기 출력
    (`extract_report_lines` 반환값)을 그대로 받아 SCE 기말 행을 BS 전기 열과 연도로 짝지어
    교차검증한다(`fin2/audit/line_anomaly.py:180-196`). 추출기에서 지우면 그 감리가 조용히
    무효화된다. 여기서 걸러야 감리는 온전하고 DB 만 가벼워진다.
    """
    if line.statement in _PERIOD_AXIS_STATEMENTS:
        return (line.col_index or 0) == 0
    return True


def store_report_lines(session, rcept_no: str, lines: list[ReportLineRow], *,
                       overwrite_manual: bool = False,
                       overwrite_reviewed: bool = False) -> int:
    """rcept_no 단위 delete-then-insert(재추출 재현성). fact_v2 처럼 셀 단위 upsert 가 아님 —
    report_lines 는 값판단이 없어 충돌 개념 자체가 없고, 재추출은 그 보고서의 이전 tree 를
    통째로 교체하는 게 자연스럽다.

    ★본문(BS/IS/CF/SCE)만 적재한다. statement='note' 는 별도 테이블 note_lines 로
    (`store_note_lines`) — 주석 볼륨(본문의 ~4.7배)을 본문 조회에서 격리(2026-07-25).

    ★★당기(col_index=0)만 적재한다 — 사용자 결정 2026-07-30(`_PERIOD_AXIS_STATEMENTS`).
    상세는 `_is_loadable` 참고.

    ★수동입력 보호(2026-09-08, 사용자 지시): 이 함수는 rcept_no 전체를 지우므로, 사람이
    직접 원문을 읽고 타이핑한 `unit_source='manual'` 행(`fin2/extract/manual_report_lines.py`
    ::store_manual_report_lines — 그쪽은 반대로 (rcept,statement,basis) 스코프라 자동추출
    산출물을 지우려면 `overwrite=True` 를 요구한다)이 이 rcept에 하나라도 있으면 **기본적으로
    거부**한다. 없으면 이 안전장치가 자동 재추출(백필 스크립트·`recheck=True` 데일리 재검사
    등, 이 함수를 직접 부르는 15개+ 호출부 전부)이 사람이 검증한 값을 조용히 덮어쓸 수
    있었다 — 반대 방향(수동이 자동을 덮어쓸 때)만 막혀 있던 비대칭을 해소. 호출부는 대부분
    이미 한 건 실패를 로그+스킵으로 흡수하는 try/except라(예: note_lines_sync.py)
    `ValueError`가 파이프라인을 막지 않고 그 rcept만 안전하게 건너뛴다. 의도적으로
    덮어써야 하면(예: 수동입력 자체가 틀렸다고 재판정) `overwrite_manual=True`를 명시.

    ★원문대조 완료 보호(R139, 2026-09-18) → **2026-09-24 사용자 결정으로 폐지·대체.**
    예전에는 `layer2_review_queue.status='pass'` 인 rcept 를 여기서 하드 거부했다. 이제
    검증 상태는 `verification` 스키마가 들고, report_lines 에 걸린 적재 트리거
    (`fin2/verification/schema.sql`::trg_finalize_load)가 **내용이 실제로 바뀐 경우에만**
    그 필링을 passed → pending 으로 되돌려 재검증 큐에 넣는다(바뀐 scope 목록과 함께).
    그래서 "passed" 는 언제나 현재 적재본 기준이고, 거부 대신 재검증으로 안전을 보장한다.
    검증 중(lease) 인 슬롯은 같은 트리거가 수정 워크트리의 적재를 막는다.
    `overwrite_reviewed` 인자는 기존 호출부 호환용으로 받기만 하고 무시한다.
    설계: docs/plans/verification_schema_two_worktree_design_2026-09-24.md §4."""
    from sqlalchemy import delete, insert, select
    from collector.models import ReportLine

    del overwrite_reviewed  # R139 retired 2026-09-24, see docstring

    if not overwrite_manual:
        has_manual = session.execute(
            select(ReportLine.id).where(
                ReportLine.rcept_no == rcept_no, ReportLine.unit_source == "manual",
            ).limit(1)
        ).first()
        if has_manual is not None:
            raise ValueError(
                f"{rcept_no} has manually-reviewed report_lines (unit_source='manual') — "
                f"refusing to auto-overwrite. Pass overwrite_manual=True if this is intentional."
            )

    body = [l for l in lines if l.statement != "note" and _is_loadable(l)]
    session.execute(delete(ReportLine).where(ReportLine.rcept_no == rcept_no))
    if not body:
        return 0

    # ★F3(2026-07-31): `table_title`·`parsed_at` 은 **행에 넣지 않는다** — 표 단위 값이라
    #   `report_tables` 로 갔다(측정된 함수종속, models.ReportTable docstring 참고).
    #   `section_path` 는 본문에서는 들여쓰기 경로라 **행마다 다르므로 그대로 둔다.**
    rows = [{k: v for k, v in l.as_row().items() if k not in _TABLE_LEVEL_COLS} for l in body]
    # ★한때 여기서 `r["parsed_at"] = None` 을 넣었다 — 모델에 파이썬측 default 가 있어서
    #   **키를 빼기만 하면 SQLAlchemy 가 대신 채웠기 때문**이다(재적재 중 482,386/482,386 행이
    #   채워진 것으로 실측). 지금은 모델에서 컬럼 자체를 뺐으므로 그 우회가 필요 없다.
    session.execute(insert(ReportLine).values(rows))
    return len(rows)


# note_lines = report_lines 구조 트윈(별도 테이블, collector/db 마이그레이션 생성). 모델 중복을
# 피하려 Core 로 raw insert 한다(컬럼명 = ReportLineRow.as_row() + parsed_at).
# ★F3(2026-07-31): 표 단위 컬럼은 `report_tables` 로 이동했다. 주석에서는 `section_path`
#   (=관장 주석 제목)도 표 단위라 함께 갔다 — 본문의 동명 컬럼(들여쓰기 경로)과 다른 것이다.
_TABLE_LEVEL_COLS = frozenset(("table_title", "parsed_at"))
_NOTE_TABLE_LEVEL_COLS = _TABLE_LEVEL_COLS | {"section_path"}

_NOTE_INSERT_COLS = (
    "corp_code rcept_no report_fiscal_year report_fiscal_period statement basis "
    "row_order depth node_role table_seq label_raw col_index "
    "col_label context_fiscal_year period_kind is_cumulative value_won value_raw adecimal "
    "unit_source header_hint source_ref context_raw value_exact"
).split()


_TABLE_SCOPES = ("all", "body", "note")


def store_report_tables(session, rcept_no: str, lines: list[ReportLineRow],
                        scope: str | None = None) -> int:
    """표 단위 메타를 `report_tables` 로 rcept 단위 delete-then-insert (F3, 2026-07-31).

    ★R219(2026-10-05) — delete 범위 = `scope` 가 다루는 statement 만.
      예전엔 rcept 의 메타를 **전부** 지웠다. 본문만 추출한(`include_notes=False`) 재적재·
      데일리 XBRL 경로가 이 함수를 부르면 주석 표 메타까지 사라졌고, 주석 표 제목
      (`section_path`)을 잃은 note_lines 는 계층3 주석 해석(D&A 등)에서 보이지 않게 됐다
      (2015+ 77,672필링, FY D&A 절반 결측). 이제:
        scope='body' → statement<>'note' 만 지우고 다시 쓴다(주석 메타 보존)
        scope='note' → statement='note' 만 (본문 메타 보존)
        scope='all'  → 전부
      None 이면 lines 에 주석 행이 있을 때 'all', 없으면 'body' 로 정한다.
      주석을 함께 적재(`store_note_lines`)하는 호출측은 주석 0행이어도 note_lines 와 짝이
      맞도록 'all' 을 명시한다.
    """
    from sqlalchemy import delete
    from collector.models import ReportTable

    if scope is None:
        scope = "all" if any(l.statement == "note" for l in lines) else "body"
    if scope not in _TABLE_SCOPES:
        raise ValueError(f"store_report_tables: unknown scope {scope!r}")

    where = [ReportTable.rcept_no == rcept_no]
    if scope == "body":
        where.append(ReportTable.statement != "note")
    elif scope == "note":
        where.append(ReportTable.statement == "note")
    if scope != "body":
        where.append(ReportTable.table_seq < ATT_TABLE_SEQ_BASE)       # R435: the notes of an attached report keep their meta
    session.execute(delete(ReportTable).where(*where))
    _prior_rows = prior_row_block_keys(lines)                                              # R411-c
    stored = [l for l in lines
              if (scope != "body" and l.statement == "note" and not note_line_excluded(l, lines)
                  and (l.basis, l.table_seq, l.row_order) not in _prior_rows)   # R411
              or (scope != "note" and l.statement != "note" and _is_loadable(l))]
    if not stored:
        return 0
    return _insert_report_tables(session, rcept_no, stored)


def _insert_report_tables(session, rcept_no: str, stored: list[ReportLineRow]) -> int:
    """Insert one `report_tables` row per (statement, basis, table_seq) of `stored`.

    행 테이블에서 뺀 값들(제목·주석 제목·단위 선언 원문)을 **표마다 한 번** 적는다.
    키는 `(rcept_no, statement, basis, table_seq)` — 함수종속이 측정된 바로 그 키다
    (`collector/models.py:ReportTable` docstring).

    ★ `section_path` 는 **주석 행에서만** 가져온다. 본문의 동명 컬럼은 들여쓰기 경로라 행마다
      다르고, 그건 계속 `report_lines` 에 남는다(같은 이름의 다른 것 — 섞으면 본문 tree 가
      표 단위로 뭉개진다).
    ★ 같은 표의 행이 서로 다른 값을 들고 있으면 **첫 값을 쓴다.** 함수종속은 측정으로 확인됐고
      (표본 300 rcept 위반 0), 그래도 어긋나는 경우는 원문 자체가 그런 것이라 판단하지 않는다.
    """
    from sqlalchemy import insert
    from collector.models import ReportTable

    now = datetime.utcnow()
    seen: dict[tuple, dict] = {}
    for l in stored:
        key = (l.statement, l.basis, l.table_seq)
        row = seen.get(key)
        if row is None:
            row = seen[key] = {
                "rcept_no": rcept_no, "statement": l.statement, "basis": l.basis,
                "table_seq": l.table_seq, "table_title": None, "section_path": None,
                "unit_decl_raw": l.unit_decl_raw, "declared_unit": None,
                "unit_kind": l.unit_kind, "unit_inherited": bool(l.unit_inherited),
                "currency": l.currency,
                "parsed_at": now,
            }
        if row["table_title"] is None:
            row["table_title"] = l.table_title
        if l.statement == "note" and row["section_path"] is None:
            row["section_path"] = l.section_path
        if row["unit_decl_raw"] is None:
            row["unit_decl_raw"] = l.unit_decl_raw
        if row["currency"] is None:
            row["currency"] = l.currency
        if row["declared_unit"] is None and l.adecimal is not None:
            row["declared_unit"] = 10 ** (-l.adecimal) if l.adecimal <= 0 else None
    if not seen:
        return 0
    session.execute(insert(ReportTable).values(list(seen.values())))
    return len(seen)


_FX_INSERT_COLS = ("rcept_no", "corp_code", "report_fiscal_year", "report_fiscal_period", "basis",
                   "table_seq", "row_order", "col_index", "seq", "currency", "amount_printed",
                   "declared_scale", "evidence", "printed")


def store_note_fx_amounts(session, rcept_no: str, fx_rows, source_doc: int | None = None) -> int:
    """R370 - delete-then-insert the foreign amounts of one filing (child of note_lines, keyed by
    the cell position). `fx_rows=None` means the caller did not read them (a plain list, or the
    XBRL-instance path whose notes come from another reader): the filing's rows stay as they are.
    An empty list means 'read, none found' and clears them.

    R435: `source_doc=None` replaces the BODY rows only (table_seq below ATT_TABLE_SEQ_BASE); `source_doc=N` replaces the rows of
    attachment N (table_seq shifted like its note_lines rows), so a body reload keeps them."""
    from sqlalchemy import text as _text

    if fx_rows is None:
        return 0
    lo = 0 if source_doc is None else source_doc * ATT_TABLE_SEQ_BASE
    hi = ATT_TABLE_SEQ_BASE if source_doc is None else (source_doc + 1) * ATT_TABLE_SEQ_BASE
    session.execute(_text("DELETE FROM note_fx_amounts WHERE rcept_no = :r AND table_seq >= :lo AND table_seq < :hi"),
                    {"r": rcept_no, "lo": lo, "hi": hi})
    if not fx_rows:
        return 0
    rows = [{"rcept_no": rcept_no, "corp_code": f.corp_code,
             "report_fiscal_year": f.report_fiscal_year,
             "report_fiscal_period": f.report_fiscal_period, "basis": f.basis,
             "table_seq": f.table_seq if source_doc is None else att_table_seq(source_doc, f.table_seq), "row_order": f.row_order, "col_index": f.col_index,
             "seq": f.fx.seq, "currency": f.fx.currency, "amount_printed": f.fx.amount_printed,
             "declared_scale": f.fx.declared_scale, "evidence": f.fx.evidence,
             "printed": f.fx.printed} for f in fx_rows]
    cols = ", ".join(_FX_INSERT_COLS)
    ph = ", ".join(f":{c}" for c in _FX_INSERT_COLS)
    session.execute(_text(f"INSERT INTO note_fx_amounts ({cols}) VALUES ({ph})"), rows)
    return len(rows)


# R435: the notes of an attached audit/review report are stored with the body filing's rcept_no and `note_lines.source_doc` =
# the attachment number (NULL = the body document). Their table_seq is shifted by source_doc * ATT_TABLE_SEQ_BASE so that
# (rcept_no, basis, table_seq) stays unique (body note tables stay below 2,400) and the table meta in report_tables does not clash.
ATT_TABLE_SEQ_BASE = 4000


def att_table_seq(source_doc: int, table_seq: int | None) -> int | None:
    return None if table_seq is None else source_doc * ATT_TABLE_SEQ_BASE + table_seq


def store_note_lines(session, rcept_no: str, lines: list[ReportLineRow], source_doc: int | None = None) -> int:
    """statement='note' 행을 note_lines 로 delete-then-insert(rcept 단위, 재현성).
    본문과 동일 원칙 — 값판단 없음. mixed lines 를 넘겨도 note 만 걸러 적재한다.

    R435: `source_doc=None` = 본문 문서. 본문 재적재는 **본문 행만** 지운다(첨부 행 보존). 본문이 어떤 기준의 주석을 이제 직접
    싣게 되면 그 기준의 첨부 행은 지운다(같은 주석이 두 번 실리지 않게). `source_doc=N` = 첨부 N 의 주석(그 첨부의 행만 교체)."""
    from sqlalchemy import text as _text

    _prior_rows = prior_row_block_keys(lines)                                           # R411-c
    notes = [l for l in lines if l.statement == "note" and not note_line_excluded(l, lines)
             and (l.basis, l.table_seq, l.row_order) not in _prior_rows]   # R411
    if source_doc is not None:
        session.execute(_text("DELETE FROM note_lines WHERE rcept_no = :r AND source_doc = :d"),
                        {"r": rcept_no, "d": source_doc})
        store_note_fx_amounts(session, rcept_no, getattr(lines, "note_fx", None), source_doc=source_doc)
        if not notes:
            return 0
        rows = [{**{k: v for k, v in l.as_row().items() if k not in _NOTE_TABLE_LEVEL_COLS},
                 "table_seq": att_table_seq(source_doc, l.table_seq), "source_doc": source_doc} for l in notes]
        cols = ", ".join(_NOTE_INSERT_COLS + ["source_doc"])
        ph = ", ".join(f":{c}" for c in _NOTE_INSERT_COLS + ["source_doc"])
        session.execute(_text(f"INSERT INTO note_lines ({cols}) VALUES ({ph})"), rows)
        return len(rows)
    session.execute(_text("DELETE FROM note_lines WHERE rcept_no = :r AND source_doc IS NULL"), {"r": rcept_no})
    store_note_fx_amounts(session, rcept_no, getattr(lines, "note_fx", None))
    if not notes:
        return 0

    rows = [{k: v for k, v in l.as_row().items() if k not in _NOTE_TABLE_LEVEL_COLS}
            for l in notes]
    cols = ", ".join(_NOTE_INSERT_COLS)
    ph = ", ".join(f":{c}" for c in _NOTE_INSERT_COLS)
    session.execute(_text(f"INSERT INTO note_lines ({cols}) VALUES ({ph})"), rows)
    prune_attachment_notes_covered_by_body(session, rcept_no)
    return len(rows)


def prune_attachment_notes_covered_by_body(session, rcept_no: str) -> int:
    """Delete the attachment note rows (and their table meta) of every basis the body document now carries itself."""
    from sqlalchemy import text as _text

    body_bases = """(SELECT basis FROM note_lines WHERE rcept_no = :r AND source_doc IS NULL AND basis IS NOT NULL)"""
    session.execute(_text(f"DELETE FROM note_fx_amounts WHERE rcept_no = :r AND table_seq >= :base AND basis IN {body_bases}"),
                    {"r": rcept_no, "base": ATT_TABLE_SEQ_BASE})
    res = session.execute(_text(f"DELETE FROM note_lines WHERE rcept_no = :r AND source_doc IS NOT NULL AND basis IN {body_bases}"),
                          {"r": rcept_no})
    session.execute(_text(f"DELETE FROM report_tables WHERE rcept_no = :r AND statement = 'note' AND table_seq >= :base "
                          f"AND basis IN {body_bases}"), {"r": rcept_no, "base": ATT_TABLE_SEQ_BASE})
    return res.rowcount


def store_attachment_report_tables(session, rcept_no: str, lines: list[ReportLineRow], source_doc: int) -> int:
    """R435: the table meta (note titles) of an attachment's notes, table_seq shifted like its note_lines rows."""
    from dataclasses import replace
    from sqlalchemy import delete
    from collector.models import ReportTable

    lo, hi = source_doc * ATT_TABLE_SEQ_BASE, (source_doc + 1) * ATT_TABLE_SEQ_BASE
    session.execute(delete(ReportTable).where(ReportTable.rcept_no == rcept_no, ReportTable.statement == "note",
                                              ReportTable.table_seq >= lo, ReportTable.table_seq < hi))
    _prior_rows = prior_row_block_keys(lines)
    stored = [replace(l, table_seq=att_table_seq(source_doc, l.table_seq)) for l in lines
              if l.statement == "note" and not note_line_excluded(l, lines) and (l.basis, l.table_seq, l.row_order) not in _prior_rows]
    return _insert_report_tables(session, rcept_no, stored) if stored else 0
