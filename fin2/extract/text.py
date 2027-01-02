"""
Track B 텍스트 추출기 (fin2 E-레이어 폴백).

ACONTEXT/ACODE 가 없는 DART 정기보고서(분기/반기 다수, 구형 연간)에서
한국어 계정명+테이블 텍스트로 fact_v2 행을 추출한다.

설계:
  - 기존 leaf 모듈(section_detector/table_extractor/account_mapper/amount_normalizer)
    재사용. **레거시 오케스트레이터(dart_xml_parser)에 의존하지 않음** → P6 폐기 대비.
  - XBRL 과 달리 권위있는 구조(ADECIMAL/ACONTEXT)가 없다. **그렇다고 추측하지 않는다**
    (2026-07-17 재설계): 연결/별도·BS/IS/CF 는 **DART 섹션**에서 확정하고, 단위는 그 표가
    **명시 선언한 것만** 쓴다. 확정 못 하는 표는 채우지 않고 **통째로 건너뛴다**(보류).
    결측 > 오염 — 추측으로 채운 값은 정상 행과 구분되지 않아 사후 제거가 불가능하다.
  - **무손실**: 매핑 실패(canonical NULL)해도 행을 버리지 않고 raw 계정명(acode)과 함께
    저장 → 추후 account_maps 보강 후 재파싱 없이 복구 가능(레거시는 미매핑 행 폐기).
  - **provenance 기록**: section_kind / mapping_stage / mapping_confidence / unit_source 를
    행마다 남긴다 → "무엇을 근거로 이 값이 됐는지"가 DB 에서 SQL 로 검증 가능.
  - fact_v2 정합:
      acode              = 정규화된 한국어 계정명(텍스트 레벨 source 개념)
      canonical_account  = account_mapper 결과(텍스트의 concept_map 역할), 미매핑 NULL
      adecimal           = 단위 배수 역산(amount_won = 표기값 × 10^(-adecimal) 불변식 유지)
      acontext_raw       = 합성 토큰 "text:..."(원 ACONTEXT 없음 → uq_fact_v2_cell 유지)
      context_parsed     = False(합성)

run.py extract2 에서 Track A(xbrl)가 0행이면 자동 폴백으로 호출.
"""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path

from loguru import logger
from lxml import etree

from parser.common.account_mapper import get_mapper, MappingResult
from parser.common.amount_normalizer import (normalize_account_name, detect_unit_declaration,
                                             detect_unit_tokens)
from parser.xml.dart_xml_parser import _parse_xml_file
from parser.xml.section_detector import (
    assign_tables_to_dart_sections, table_direct_rows,
    SEC_CONSOL_FS, SEC_SEP_FS, SEC_LEGACY_FS, SEC_LEGACY_APPENDIX,
    SEC_AUDIT_ATTACH_SEP, SEC_AUDIT_ATTACH_CONSOL,
    iter_section_elements, table_has_amount_rows,
)
from parser.xml.table_extractor import extract_rows, _get_cells
from fin2.extract.xbrl import ExtractedFact
from fin2.extract.statement_titles import (
    title_text, title_text_owned, title_text_for_classify,
    classify_statement_in_body_section, statement_name_followed_by_prose, SECTION_CODE_OF,
    _is_metadata_only, _STMT_TITLE, _HEADER_LABEL_RE, _is_bare_structural_marker,
    classify_legacy_statement_heading, is_legacy_note_marker,
    owned_merged_title, titleless_bs_start, is_substatement_marker,
)

# 섹션 코드 → (basis, period_kind)
_SECTION_META = {
    "BS_C": ("consolidated", "instant"),
    "IS_C": ("consolidated", "duration"),
    "CF_C": ("consolidated", "duration"),
    "BS_S": ("separate", "instant"),
    "IS_S": ("separate", "duration"),
    "CF_S": ("separate", "duration"),
    # 자본변동표 — 계층2 전용. period_kind=None: SCE 는 instant(잔액)와 duration(변동)이 한 표에
    # 섞여 행마다 다르므로 표 단위로 주장하지 않는다(계층3 이 행에서 판단).
    "SCE_C": ("consolidated", None),
    "SCE_S": ("separate", None),
    # 이익잉여금처분계산서/결손금처리계산서(K-GAAP 전용) — pre-2015 계층2 2차 패스 전용.
    # SCE 와 같은 이유로 period_kind=None(미처분 기초잔액=instant, 처분 항목=duration 이 한
    # 표에 섞임) — 표 단위로 주장하지 않고 계층3 판단에 맡긴다.
    "APPR_C": ("consolidated", None),
    "APPR_S": ("separate", None),
}

# 보고서 기간(fiscal_period) → fact_v2 period_type
_PERIOD_TYPE = {"FY": "FY", "H1": "FH", "Q1": "FQ", "Q3": "FQ", "Q2": "FQ"}


def _adecimal_from_unit(unit: int) -> int:
    """단위 배수 → ADECIMAL 역산. 1→0, 1000→-3, 1000000→-6. (amount_won 불변식 유지)"""
    if unit <= 1:
        return 0
    return -int(round(math.log10(unit)))


# ★R111(2026-09-13, 2015+ IS_separate 항목수 분포 이상치 조사 중 발견) — 파워넷
# (00231354) 20150515001597 실측: 2단 헤더 셀이 글자당 공백을 넣는 옛 강조체
# ("3 개 월", "누  적")를 쓰는데 옛 정규식(`3 개월` 한 칸만 허용, `누적` 공백 자체를
# 불허)이 매칭 못 함 → `_interim_cumulative_cols()`가 None을 반환해 반기·분기 IS
# 본문 전체가 유실됨(당기 재무제표 관련 report_lines가 EPS 각주 1~4줄만 남고 나머지
# 전부 소실 — 90건/40개사 실측 확인, 대부분 2015~2016년 K-GAAP 잔존 서식).
# `consolidation_evidence.py`의 "해\s*당\s*사?\s*항?..." 패턴과 동일한 함정
# ([[feedback-grep-euckr-locale-trap]]과는 별개, 글자당 공백 강조체 카테고리) — `\s*`로
# 글자 사이 공백을 전부 허용해 해결.
# R247 — "6개월"/"9개월"/"12개월" 열머리글은 누적이다(table_extractor._SUBTYPE_CUM_RE 와 같은 정의).
_CUM_RE = re.compile(r"누\s*적|누\s*계|(?<![0-9])(?:6|9|12)\s*개\s*월")
_THREE_M_RE = re.compile(r"3\s*개\s*월|삼\s*개\s*월")


def _interim_cumulative_cols(table) -> dict[int, int] | None:
    """
    반기/3분기 IS·CF 표의 2단 헤더(제N기 × [3개월|누적])에서 **누적 금액컬럼만** 골라
    {amount_position: period_offset} 을 반환한다. 누적/3개월 구분이 없으면 None(현 동작 유지).

    배경: Track B 가 위치순으로 col_index 를 매겨, [당기3개월, 당기누적, 전기3개월, 전기누적]
    레이아웃에서 당기3개월(Q)을 당기누적으로 오라벨하고 연도까지 밀렸음. 헤더의 '누적' 토큰
    위치로 누적컬럼만 추출하면 표준 반기/누적 지표가 정확해진다.

    amount_position 은 데이터행 금액셀(라벨 제외)의 0-base 인덱스. period_offset 은
    0=당기, 1=전기, ... (누적컬럼 등장 순서).
    """
    from parser.xml.table_extractor import _get_cells
    for tr in table.findall(".//TR"):
        cells = _get_cells(tr)
        joined = "".join(cells)
        if not _CUM_RE.search(joined) or not _THREE_M_RE.search(joined):
            continue  # 2단(3개월/누적) 헤더가 아니면 대상 아님
        # 라벨/빈 선두 셀 제거 → 금액컬럼 헤더와 정렬
        sub = list(cells)
        while sub and not (_CUM_RE.search(sub[0]) or _THREE_M_RE.search(sub[0])):
            sub.pop(0)
        cum = [i for i, c in enumerate(sub) if _CUM_RE.search(c)]
        if not cum:
            continue
        return {pos: off for off, pos in enumerate(cum)}
    return None


_FIN_TYPE_TAG_RE = re.compile(rb'FIN_TYPE"[^>]*>([A-Za-z]+)')
_FIN_TYPE_CORP_CACHE: dict[str, str] = {}   # corp_dir(str) → 다른 필링에서 빌려온 FIN_TYPE


def _fin_type_tag_in_root(root) -> str | None:
    """이 문서 자체의 SUMMARY EXTRACTION FIN_TYPE 태그 원문값. 없으면 None."""
    for ex in root.findall(".//EXTRACTION"):
        if ex.get("ACODE", "") == "FIN_TYPE":
            return (ex.text or "").strip() or None
    return None


def _fin_type_tag_in_file(path: Path) -> str | None:
    """XML 파일 **바이트**에서 FIN_TYPE 태그값만 빠르게 찾는다 — 전체 lxml 파싱 없이,
    인코딩 변환도 없이. 값 자체가 순수 ASCII 코드(A/B/그 외)라 바이트 정규식으로 충분하고,
    한글 인코딩(CP949/EUC-KR/UTF-8 혼재) 문제를 원천적으로 피한다."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    m = _FIN_TYPE_TAG_RE.search(data)
    return m.group(1).decode("ascii") if m else None


def _lookup_fin_type_from_sibling_filing(file_path) -> str | None:
    """R98(2026-09-12) — 분기/반기 보고서는 FIN_TYPE 태그가 원래 없다(실측: 자비스
    01174038 분기 원문 18건 전수 태그 없음, 연간 원문은 전부 있음). 이 값은 회사 단위
    속성(종속회사 유무)이라 보고서마다 거의 안 바뀌므로, 태그가 없을 때 무조건 'A'로
    가정하는 대신 **같은 회사의 다른 필링(annual/half, 태그를 가진 것)에서 빌려온다.**

    실측 발견 계기: 자비스는 연결재무제표가 없는 회사(사용자 확인)인데 분기 필링에
    태그가 없어 기본값 'A'로 잘못 판정됐다 — PDF/HTML 복구 경로(`reconcile()`)가
    존재하지도 않는 연결 수치를 찾다가 "판정불가"로 `report_recon_candidates` 에
    헛되이 등록됨(20181114002329, 사용자 확인 후 삭제).

    `raw_report/<시장>/<corp_code>_<회사명>/<report_type>/<연도>/<rcept>.xml` 트리
    규약에 의존 — 그 규약과 다르면(다른 프로젝트/테스트 픽스처 등) 조용히 실패해 호출측
    폴백('A')으로 넘어간다(R6 원칙, 모르면 확장 않음). 대상 연도와 **가장 가까운** 연간/
    반기 필링을 우선한다(오래된 회사가 나중에 종속회사를 갖게 되는 등 실제로 fin_type이
    바뀔 수 있어 "아무거나 최신"보다 "이 시점에 가장 가까운 것"이 더 정확하다).

    `corp_code` 를 인자로 받지 않는다 — `file_path` 하나로 회사 폴더까지 그대로
    유도되므로(캐시 키도 그 폴더 경로), 이 함수를 쓰는 모든 호출측이 이미 갖고 있는
    `file_path` 만 추가로 넘기면 되게 해 배선을 최소화했다."""
    try:
        fp = Path(file_path)
        target_year = int(fp.parent.name)
        corp_dir = fp.parents[2]
    except (IndexError, TypeError, ValueError):
        return None
    cache_key = str(corp_dir)
    if cache_key in _FIN_TYPE_CORP_CACHE:
        return _FIN_TYPE_CORP_CACHE[cache_key]
    candidates: list[tuple[int, Path]] = []
    for report_type in ("annual", "half"):
        rt_dir = corp_dir / report_type
        if not rt_dir.is_dir():
            continue
        for year_dir in rt_dir.iterdir():
            if not year_dir.name.isdigit():
                continue
            year = int(year_dir.name)
            candidates.extend((year, p) for p in year_dir.glob("*.xml"))
    candidates.sort(key=lambda t: (abs(t[0] - target_year), -t[0]))
    for _, cand in candidates:
        ft = _fin_type_tag_in_file(cand)
        if ft:
            _FIN_TYPE_CORP_CACHE[cache_key] = ft
            return ft
    return None


def _detect_fin_type(root, *, file_path: "str | Path | None" = None) -> str:
    """SUMMARY EXTRACTION 의 FIN_TYPE (A=연결있음/B=별도만; 그 외 값도 실측됨 — 예 'Z',
    의미 DART 비공개/미문서화, 호출측은 `== 'B'` 처럼 "연결 없음이 확실한 값"만 좁게
    비교하므로 새 코드값이 섞여도 안전). 이 문서 자체에 태그가 있으면 그대로 쓴다.

    ★R98(2026-09-12) — 없을 때(분기/반기는 원래 이 태그가 없다) 무조건 'A' 로 가정하던
    것을, `file_path` 가 주어지면 **같은 회사의 annual/half 필링에서 빌려오도록** 확장
    (`_lookup_fin_type_from_sibling_filing`). 회귀 없음 — `file_path` 를 안 넘기는 기존
    호출(및 규약 밖 경로)은 그대로 완전 폴백."""
    tag = _fin_type_tag_in_root(root)
    if tag:
        return tag
    if file_path:
        borrowed = _lookup_fin_type_from_sibling_filing(file_path)
        if borrowed:
            return borrowed
    return "A"


def _synth_acontext(basis: str, period_kind: str, col_idx: int, ctx_fy: int | None,
                    stmt: str = "") -> str:
    """텍스트 셀의 합성 컨텍스트 토큰(고유성 키). 원 ACONTEXT 부재를 명시.

    ★ stmt(BS/IS/CF) 포함: 같은 계정명(acode)이 손익계산서와 현금흐름표 양쪽에 등장하는 경우
    (예 '당기순이익(손실)' = IS 총당기순이익 + CF 간접법 시작라인)가 둘 다 period_kind='duration'
    이라 stmt 없이는 acontext_raw 가 충돌 → uq_fact_v2_cell 에서 한쪽(주로 IS net_income)이 소실.
    stmt 를 키에 포함해 IS/CF 셀을 분리한다(BS 는 'instant'라 기존에도 분리됐으나 일관성 위해 포함)."""
    return f"text:{stmt}:{basis[:3]}:{'e' if period_kind == 'instant' else 'd'}:c{col_idx}:{ctx_fy}"


def _canonical_of(mapping: MappingResult) -> str | None:
    """매핑 결과 → 적재할 canonical. **퍼지 매치는 canonical 을 주지 않는다**(추측 금지).

    퍼지(Stage 3)는 '포함 관계면 0.90~0.99' · 'Jaro-Winkler ≥ 0.88' 로 **닮았다는 이유만으로**
    표준계정을 부여한다. 부분포함은 사실상 무조건 승리라 과잉매핑이 기본값이고, account_mapper 의
    가드 6종(EBT·포괄손익귀속·지분법·계속영업·영업외·주당)이 전부 **사고 후 retrofit** 이라는 것이
    그 증거다 — 가드는 이미 터진 오매핑만 막을 뿐 아직 안 터진 것은 그대로 통과한다.

    ⟹ exact/normalized(사전 일치)와 guard(명시 규칙)만 canonical 을 갖는다.
    행 자체는 버리지 않는다(무손실 원칙): canonical 이 없어도 acode 원문 + mapping_stage='fuzzy'
    로 남으므로 alias 보강 후 **재파싱 없이 승격**할 수 있고, 그때까지 소비계층은 이 행을 보지
    못한다(canonical NULL = build 의 수집 대상 아님).

    ── ★ 이걸 켠 대가와 갚는 법 (2026-07-17 실측, 2015+ 무작위 287보고서) ──────────────
    퍼지는 두 가지 일을 **동시에** 하고 있었다. 끄면 둘 다 멈춘다:

      (B) **과잉매핑** — 이번 재구축의 표적. 없어지는 게 정답:
          '금융부채'→bs.short_term_debt · '기타무형자산'→bs.intangibles(무형자산의 부분집합!) ·
          '매출채권 및 기타유동채권'→bs.trade_receivables · 'I. 현금및예치금'→bs.cash
          (뒤 둘은 _FUZZY_BLOCK 의 '현금및예적금' 과 **같은 계열**의 합산성 라벨이다).

      (A) **정당한 표기변형 구제** — alias 미등록이라 퍼지로만 붙던 것. 이건 **빚**이다:
          '법인세비용(수익)'(alias='법인세비용(이익)') · '판매비와일반관리비'(alias='판매비와관리비')
          · '경상연구개발비'(alias='연구개발비') · '지배기업의 소유주에게 귀속되는 당기순이익(손실)'
          ⟹ 실측 **287건 중 214건(74.6%)** 에서 std_v2 소비 canonical 이 사라진다:
             is.controlling_ni 130 · bs.trade_payables 70 · bs.trade_receivables 64 ·
             bs.controlling_equity 54 · is.tax_expense 47 · is.net_income 25 …

    (A)는 **Phase C 패턴루프에서 account_maps alias 승격으로 갚는다**(값을 손으로 넣는 게 아니라
    파서를 고친다 — 계획 §2 원칙 4). 갚기 전에는 커버리지가 크게 빈다: **재구축 결과를 DB 에
    반영하기 전에 반드시 (A) 승격을 끝낼 것.** 작업목록은 이제 SQL 로 뽑을 수 있다 —
    `SELECT acode, count(*) FROM fact_v2 WHERE mapping_stage='fuzzy' GROUP BY 1 ORDER BY 2 DESC`
    (이 stage 기록이 없던 게 애초에 (A)/(B)를 구분 못 하던 이유였다).
    """
    if mapping.stage == "fuzzy":
        return None
    if mapping.account_code.startswith("unknown."):
        return None
    return mapping.account_code


def _row_to_fact(
    *, row, col_idx, amount, basis, period_kind, mapping: MappingResult,
    corp_code, rcept_no, report_fiscal_year, report_fiscal_period,
    fiscal_period, unit, fs_type, section_kind,
) -> ExtractedFact:
    ctx_fy = report_fiscal_year - col_idx
    canonical = _canonical_of(mapping)
    is_cumulative = period_kind == "duration" and fiscal_period != "FY"
    acode = (normalize_account_name(row.account_name) or row.account_name)[:120]
    return ExtractedFact(
        corp_code=corp_code,
        rcept_no=rcept_no,
        report_fiscal_year=report_fiscal_year,
        report_fiscal_period=report_fiscal_period,
        acode=acode,
        basis=basis,
        context_fiscal_year=ctx_fy,
        col_index=col_idx,
        period_kind=period_kind,
        period_type=_PERIOD_TYPE.get(fiscal_period, "FY"),
        is_cumulative=is_cumulative,
        extra_dims=None,
        is_dimensional=False,
        adecimal=_adecimal_from_unit(unit),
        amount_won=amount,
        source_format="xml_text",
        source_ref=f"{fs_type}/{row.account_name[:80]}"[:180],
        acontext_raw=_synth_acontext(basis, period_kind, col_idx, ctx_fy, fs_type.split("_")[0]),
        context_parsed=False,
        canonical_account=canonical,
        # provenance: 이 행이 어느 DART 섹션에서 왔고, canonical 을 무슨 근거로 얻었고,
        # 단위를 어디서 읽었는지. 이 경로는 선언 단위만 통과시키므로 unit_source 는 항상 declared.
        section_kind=section_kind,
        mapping_stage=mapping.stage,
        mapping_confidence=mapping.confidence,
        unit_source="declared",
    )


# R264 switch - see `_detect_body_statement_tables` (SCE data printed under the next statement heading).
_R264_SCE_DATA_UNDER_NEXT_HEADING = True

# R265 switch - see `_headerless_sce_continuation`.
_R265_HEADERLESS_SCE_CONTINUATION = True

# R263 switch - see `_detect_body_statement_tables` (titleless IS right after the BS).
_R263_TITLELESS_IS_AFTER_BS = True
# R281 - a balance-sheet body printed under an income-statement heading (대성창투 20191114001034
# separate: the `분기 재무상태표` heading holds only the period table, the BS body follows the
# `분기 포괄손익계산서` heading, and the real IS body follows with no heading). A table titled as an
# IS that reads as a balance sheet and not as an income statement is the BS body; R263 then takes
# the untitled IS body after it.
_R281_BS_BODY_UNDER_IS_HEADING = True
_R383_LEGACY_FS_ETC_HEADING_BS = True       # R383: '2. 재무제표 등' heading -> separate BS in the legacy walker


_SCE_DATE_ROW_RE = re.compile(r"^\d{4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}")


def _headerless_sce_continuation(tbl, prev) -> bool:
    """R265 - a table with no header row whose first row opens a dated balance (`2015.1.1(보고금액)`)
    and has the same cell count as the last row of the previous SCE table continues that table."""
    from parser.xml.table_extractor import _get_cells
    rows, prows = table_direct_rows(tbl), table_direct_rows(prev)
    if not rows or not prows:
        return False
    first = _get_cells(rows[0])
    last = _get_cells(prows[-1])
    if not first or not last or len(first) != len(last):
        return False
    return bool(_SCE_DATE_ROW_RE.match(re.sub(r"\s+", "", first[0]).replace("\u3000", "")))


def _titled_as_is(tbl, include_sce: bool) -> bool:
    """True when the table carries its own income-statement title (R263 guard)."""
    for title in (title_text_owned(tbl), title_text_for_classify(tbl)):
        if classify_statement_in_body_section(title, include_sce=include_sce) == "IS":
            return True
    return False


_R308_NOTE_MARK_TITLE = True
_NUMBERED_HEADING_RE = re.compile(r"(?:^|[\s.])(?:[가-하]|\d{1,2})\.\s*\S*표(?:\s|$)")


# R312 (2026-11-15): a table whose own title is a note sentence ('(1) 당분기말과 전기말 현재 각 보고부문에 대한
# 재무상태표는 아래와 같습니다.', '22. 현금흐름표 (1) 보고기간종료일 현재 현금및현금성자산의 내역은 다음과 같습니다') names the
# statement it talks about; it is a note table, not the statement. The web-view print of a 첨부정정 puts the note
# tables into the statement section, and the segment balance sheet of 유진증권 20181115000123 (1.53T) fed total
# assets / liabilities next to the real 7.2T (DQ3 in 2018Q3).
_R312_NOTE_SENTENCE_TITLE = True
_NOTE_SENTENCE_RE = re.compile(r"(?:다음과|아래와)\s*같(?:습니다|으며|다)")


def _is_note_sentence_title(title: str) -> bool:
    return bool(_NOTE_SENTENCE_RE.search(title or ""))


def _is_remark_title(title: str) -> bool:
    """A title that starts with '※' is a remark, unless a numbered statement heading follows the note in the same
    paragraph ('※ ...소급재작성되지 아니하였습니다.  라. 연결현금흐름표', 신영증권 20181109000307)."""
    t = (title or "").lstrip()
    return t.startswith("※") and not _NUMBERED_HEADING_RE.search(t)


def _detect_body_statement_tables(root, fin_type: str,
                                  include_sce: bool = False) -> dict[str, list[tuple]]:
    """**DART 섹션 기반 본문표 식별**(2026-07-17 재설계).

    `2.연결재무제표` / `4.재무제표` 섹션 **내부 표만** 본문 후보로 삼는다. 주석·요약은
    다른 섹션이므로 **후보에 진입조차 못 한다**.

    ── 왜 바꿨나 ────────────────────────────────────────────────────────────
    구버전은 문서의 **모든 TABLE**(`root.findall(".//TABLE")`)을 후보로 놓고 표제 정규식으로
    주석·요약을 걸러냈다. 그 정규식(`classify_statement_title`)에 사각지대가 있어
    (접두 `반기`/`분기` 미허용 + 재무제표명 내부 공백 미처리) DB손해보험 20230927000457 은
    **6개 섹션이 전부 거부**돼 레거시 폴백으로 떨어졌고, 앵커 없는 폴백이 **주석표**를 집어
    별도 이익잉여금 **8.5경원**(정답 8.56조 × 10⁶)이 소비계층까지 적재됐다.

    ── 실측 근거 ────────────────────────────────────────────────────────────
    · 무작위 400건(fy≥2015): 표준 5섹션 보유 **399/400(99.8%)**
    · 본문 섹션 표 **6,229** vs 주석 섹션 표 **149,831** → **전체 표의 96%가 주석**
    · 검증: DB손해보험 6/6 섹션 정상 검출(구버전 0/6) · 3S 6/6 · 메가스터디 6/6

    ⚠ 이 경로는 **2015+ 서식 전용**이다(사용자 결정). 2000~2008 은 위치 미확인 → Track 3
    별도 트랙. 해당 시대는 여기서 빈 dict 가 나오고 호출측이 보류 처리한다.

    ★ 구형 레이아웃(`XI. 재무제표 등`) 보완 — 2026-08-04.
      본문 섹션이 **하나도 없는** 문서에 한해 `_detect_legacy_body_statement_tables` 로
      넘긴다(아래 함수 docstring 에 실측 근거). 본문 섹션이 있으면 이 폴백은 발동하지
      않으므로 기존 102,067건의 동작은 그대로다 — 순수 가산.

    반환: {section_code: [(table_elem, unit, section_kind), ...]}.
    """
    sec_tables = assign_tables_to_dart_sections(root)
    if not sec_tables.get(SEC_CONSOL_FS) and not sec_tables.get(SEC_SEP_FS):
        return _detect_legacy_body_statement_tables(root, fin_type, include_sce)
    groups: dict[str, list[tuple]] = {}

    for sec_kind, basis in ((SEC_CONSOL_FS, "consolidated"), (SEC_SEP_FS, "separate")):
        if basis == "consolidated" and fin_type == "B":
            continue  # 연결 없는 기업의 연결 표 무시
        tbls = sec_tables.get(sec_kind, [])
        # R4-2 §3-B 위치 조건(포시에스 패턴) — 섹션의 첫 **금액표** 인덱스를 미리 구해둔다.
        # `titleless_bs_start` 는 이 인덱스와 일치할 때만 시도한다(그 아래 참고).
        first_amount_idx = next(
            (i for i, t in enumerate(tbls) if table_has_amount_rows(t)), None)
        last_sce_tbl = None            # R265 - previous SCE table of this section.
        last_stmt: str | None = None   # R142 — 하위표 연속(§ 아래 substatement 분기) 전용.
        for idx, tbl in enumerate(tbls):
            # 섹션이 이미 '본문'을 보장하므로 주석 배제 가드가 불필요 → 재무제표명만 본다
            # (공백·반기/분기 접두 허용). 자본변동표(SCE)는 분류기가 배제한다 —
            # include_sce=True(계층2 report_lines 전용)일 때만 'SCE' 로 통과시킨다.
            # ★분류용 표제는 데이터표 경계를 넘지 않는다(남의 재무제표 제목 차용 방지).
            _owned_title = title_text_owned(tbl)
            stmt = classify_statement_in_body_section(_owned_title, include_sce=include_sce)
            if stmt is not None and statement_name_followed_by_prose(_owned_title):
                stmt = None         # R385 - a prose paragraph that mentions a statement name is not a title
            if stmt is None:
                # 요약재무정보 서식: 제목과 단위가 별도 <P> 로 분리돼 데이터표의 직전 형제가
                # 단위줄('(단위:천원)')이라 title_text 가 제목을 못 읽는다. 단위줄 1칸만 건너뛰고
                # 재시도(엠로/에스앤디 등 구형 KOSDAQ 요약; v2 는 XBRL 로 잡던 것). 가산적.
                _retry_title = title_text_for_classify(tbl)
                stmt = classify_statement_in_body_section(_retry_title, include_sce=include_sce)
                if stmt is not None and statement_name_followed_by_prose(_retry_title):
                    stmt = None     # R385 - a prose paragraph that mentions a statement name is not a title
            # R4-2(2026-08-05, docs/plans/merged_title_data_table_r4-2_2026-08-05.md) —
            # 위 둘이 **모두** 실패했을 때만 시도하는 최후 폴백 2종. 반드시
            # `table_has_amount_rows(tbl)`(=`_table_has_data_rows`) 가 참인 표에만 적용한다 —
            # 그렇지 않으면 표제/데이터표 분리 서식의 순수 제목표에도 걸려 다음 idx 의 정상
            # 분류와 중복 append 된다(owned_merged_title 문서화 참고, 광범위 서식이라 위험).
            used_merged_title = False
            if stmt is None and _table_has_data_rows(tbl):
                stmt = owned_merged_title(tbl, include_sce=include_sce)
                used_merged_title = stmt is not None
            if stmt is None and idx == first_amount_idx and titleless_bs_start(tbl):
                stmt = "BS"
            # R263 - an income statement printed with no title of its own right after the balance
            # sheet (인카금융 20170516000038 separate: only the period/unit table sits between them).
            # Taken only when the table reads as an IS by its row labels, is not a BS, and no IS has
            # been read in this section yet.
            if (_R263_TITLELESS_IS_AFTER_BS and stmt is None and last_stmt == "BS"
                    and _table_has_data_rows(tbl) and _looks_like_income_statement(tbl)
                    and not _looks_like_balance_sheet(tbl)
                    and not groups.get(SECTION_CODE_OF[(basis, "IS")])
                    and not any(_titled_as_is(t, include_sce) for t in tbls[idx + 1:])):
                stmt = "IS"
            # ★R142(2026-09-19) — 재무제표 하나가 기간대역별 하위표 2개로 쪼개지고, 뒤쪽
            # 하위표의 표제가 재무제표명을 아예 반복하지 않는 서식("(2) 개별재무제표
            # (2015년 및 2016년)")일 때, 직전에 성공적으로 분류된 statement 를 그대로
            # 물려받는다 — 새 statement 로 넘어간 게 아니라 **같은 재무제표의 다음
            # 기간대역**이라는 뜻이기 때문이다(`is_substatement_marker` 문서화 참고).
            # 실측: 삼성바이오로직스 20170331005571 별도 자본변동표 — 당기(2016) 데이터가
            # 담긴 26행 표 전체가 이 서식 때문에 유실됐었다(layer2 review campaign fail #3).
            if (stmt is None and last_stmt is not None and _table_has_data_rows(tbl)
                    and is_substatement_marker(title_text_for_classify(tbl))):
                stmt = last_stmt
            # ★R148(2026-09-20) — 자본변동표가 페이지 폭 제약으로 **표지 문구조차 없이**
            # 물리적 <TABLE> 2개로 분할되는 서식(R142와 달리 뒤쪽 표에 "(N) ...재무제표
            # (기간)" 같은 최소한의 마커도 없다 — 앞 표 마지막 행 바로 다음에 새 <TABLE>이
            # 시작하고, 자기 THEAD 에 SCE 열이름(자본금/자본잉여금/이익잉여금 등)을 그대로
            # 반복한다). 텍스트 표지가 전혀 없으므로 `is_substatement_marker` 로는 못 잡는다
            # — 표 자신의 내용(SCE 자본 구성요소 열이름 ≥3개, `_looks_like_equity_changes_
            # header`, R127 이 이미 쓰던 판정근거)으로만 이어붙인다(R6: 표제가 아니라 내용
            # 기반). last_stmt=="SCE" 로 좁혀 다른 재무제표의 헤더리스 연속표에는 적용하지
            # 않는다. 실측: 신한지주 20220316000748(2021FY)·20190401004307(2018FY) —
            # 당기(연도말) 롤포워드 구간 표 전체가 이 서식 때문에 유실됐었다(layer2 review
            # 원문전체대조 캠페인 이슈#7·#8).
            if (stmt is None and last_stmt == "SCE" and _table_has_data_rows(tbl)
                    and _looks_like_equity_changes_header(tbl)):
                stmt = last_stmt
            # R265 - the current-period block printed as a second SCE table without any header row
            # (미스터블루 20150817000492 separate: `2015.1.1(보고금액)` ... `2015.6.31(당반기말)`).
            if (_R265_HEADERLESS_SCE_CONTINUATION and stmt is None and last_stmt == "SCE"
                    and last_sce_tbl is not None and _table_has_data_rows(tbl)
                    and _headerless_sce_continuation(tbl, last_sce_tbl)):
                stmt = "SCE"
                tbl.set("data-r265", "1")   # the SCE emitter reads the labels from the previous table
            # R4-2 §3(2026-08-07) — 위 폴백 2종도 실패했을 때, 표 자신이 섹션의 첫 번째
            # 금액표이고 표 **안**에서 헤더행이 재등장하면(복수 재무제표가 한 물리적 TABLE 에
            # 이어붙은 서식) 헤더 재등장 지점으로 잘라 각각 분리 처리한다(실측 이노시뮬레이션
            # 20190405000147·20200330004128 — 자세한 근거는 `_split_headed_multi_statement_table`
            # 문서화 참고). 이 idx 는 이 폴백으로 완결되므로 아래 단일-stmt 경로를 타지 않는다.
            if stmt is None and idx == first_amount_idx:
                multi = _split_headed_multi_statement_table(tbl)
                if multi is not None:
                    for sub_stmt, sub_tbl in multi:
                        if sub_stmt == "SCE" and not include_sce:
                            continue
                        sub_code = SECTION_CODE_OF[(basis, sub_stmt)]
                        groups.setdefault(sub_code, []).append((sub_tbl, None, sec_kind))
                    continue
            # 내용기반 **BS오분류 교정**(타이트): BS 로 분류됐으나 IS 내용(매출+영업이익)을 갖고
            # BS 내용(자산총계 등)이 **없는** 표만 IS 로 교정한다. 직전 형제가 'X 재무상태표는
            # 재작성…' 주석이라 BS 로 오분류된 무제목 IS(지노믹트리 2016) 만 정확히 겨냥 —
            # None/정상분류/실제 BS 는 안 건드려 과도발동(컴투스 IS 138→591) 회피.
            if (stmt == "BS" and _table_has_data_rows(tbl)
                    and _looks_like_income_statement(tbl)
                    and not _looks_like_balance_sheet(tbl)):
                stmt = "IS"
            if (_R281_BS_BODY_UNDER_IS_HEADING and stmt == "IS" and _table_has_data_rows(tbl)
                    and _looks_like_balance_sheet(tbl) and not _looks_like_income_statement(tbl)
                    and not groups.get(SECTION_CODE_OF[(basis, "BS")])):
                stmt = "BS"
            # R308 - a table under a remark paragraph ('※ 재무상태표 주요사항 요약', '※ 기타계정 재분류 사항 ...
            # 포괄손익계산서상 ...') is a summary / reclassification table, not the statement: its heading only
            # names the statement it talks about (아이로보틱스 20240321001573, 삼익THK 20150330000271).
            if (_R308_NOTE_MARK_TITLE and stmt is not None and stmt != "SCE"
                    and _is_remark_title(title_text_owned(tbl))):
                stmt = None
            if _R312_NOTE_SENTENCE_TITLE and stmt is not None and stmt != "SCE":
                owned = title_text_owned(tbl)
                if _is_note_sentence_title(owned):
                    stmt = None
                elif (classify_statement_in_body_section(owned, include_sce=include_sce) is None
                      and _is_note_sentence_title(title_text_for_classify(tbl))):
                    # a second table under the same note sentence has no title of its own: the title that
                    # classified it is the neighbouring one
                    stmt = None
            if stmt is None:
                continue
            last_stmt = stmt   # R142 — 다음 표가 substatement 표지를 만났을 때 물려줄 값.
            if stmt == "SCE":
                last_sce_tbl = tbl   # R265
            # ★내용 기반 최종 가드 — 표제가 CF/BS/IS 를 가리켜도 **행 라벨이 처분계산서**면
            #   본문이 아니다(계양전기 20220420000289: 제목표가 현금흐름표와 동일 문자열).
            # ★R164(2026-09-22) — 단, **내용으로 SCE 임이 확인된 표에는 이 가드를 적용하지
            #   않는다.** `_looks_like_appropriation` 은 ①처분계산서 계정이 있고
            #   ②`_REAL_STMT_ROW_RE`(자산총계·매출액·영업활동현금흐름…)가 **없을** 때 참인데,
            #   그 ②는 BS/IS/CF 에서만 판별력이 있다 — SCE 의 행 라벨은 변동사유이고 헤더 행은
            #   자본 구성요소 이름이라 ②가 **구조적으로 절대 매칭되지 않는다**. 그래서
            #   '미처분이익잉여금'(정상적인 자본 구성요소!)을 품은 SCE 는 예외 없이 처분계산서로
            #   오판돼 표 전체가 버려졌다. 실측: 한화오션 20170515004751 별도 SCE 74행 통째
            #   유실 — 그 표의 블록 헤더 행 첫 셀이 '미처분이익잉여금재평가차익'(열이름 2개가
            #   한 셀에 병합)이라 ①이 성립했고, 연결 SCE 에는 그 열이 없어 **같은 필링에서
            #   연결만 정상**이라는 비대칭이 생겼다(캠페인 이슈#30).
            #   전수 스캔(2015+): 127필링·131표·원문 4,279행(`scripts/scan_r164_sce_
            #   appropriation_guard.py`). pre-2015 는 다른 탐지기를 타므로 영향 없다.
            #   ★가드를 통째로 풀지 않고 **양성 증거**(SCE 자본 구성요소 열 ≥3개,
            #   `_looks_like_equity_changes_header` — R127/R148 이 이미 쓰는 판정)를 요구한다:
            #   표제와 내용이 모두 SCE 를 가리킬 때만 면제다(R6 — 짐작으로 가드를 약화시키지
            #   않는다).
            sce_confirmed = stmt == "SCE" and _looks_like_equity_changes_header(tbl)
            if (_table_has_data_rows(tbl) and not sce_confirmed
                    and _looks_like_appropriation(tbl)):
                continue
            section_code = SECTION_CODE_OF[(basis, stmt)]
            # ★R127(2026-09-15) — 표제(CF/IS/BS)와 표 내용(SCE 자본항목 열)이 어긋나면
            # 표제를 믿지 않는다(원문 자체의 캡션 위치 오류, 위 `_looks_like_equity_
            # changes_header` docstring 참고). "데이터 없음"으로 간주해 아래 제목표/
            # 데이터표 분리 서식 분기로 넘겨, 뒤에 orphan 으로 남은 진짜 데이터표를
            # 계속 찾게 한다 — 그 표에서마저 못 찾으면 보류(짐작보다 낫다, R6).
            misattached_sce = (
                stmt != "SCE" and _table_has_data_rows(tbl) and _looks_like_equity_changes_header(tbl)
                and not (_looks_like_balance_sheet(tbl) or _looks_like_income_statement(tbl)
                         or _looks_like_cashflow(tbl)))
            # sec_kind 를 그대로 들고 간다(basis 에서 되유도하지 않음) — 적재된 행의
            # section_kind 는 **실제로 귀속된 섹션**이어야 감사에 쓸 수 있다.
            # ★R194 — 거울 가드: SCE 표제 아래 표 자신이 IS/CF 내용이면(원문 표제 오기, 디케이앤디
            #   20190401005200 — 손익계산서 표에 '연결자본변동표' 표제) 표제를 믿지 않는다.
            misattached_face = (
                stmt == "SCE" and _table_has_data_rows(tbl)
                and _looks_like_income_or_cashflow_face(tbl))
            if _table_has_data_rows(tbl) and not misattached_sce and not misattached_face:
                # 정상 서식: 제목+데이터가 한 표(단위는 그 표가 명시 선언한 것만 신뢰).
                unit = declared_unit(tbl)
                # R4-2: 병합표(owned_merged_title 로 확정된 표)만 표 **내부** 메타행에서
                # 단위를 추가로 찾는다 — declared_unit 은 직전 형제/표 첫 행만 보므로 여기
                # 있는 단위(제목 다음 몇 행)를 못 찾는다. 정상 표에 이 스캔을 걸면 첫 행이
                # 이미 헤더/데이터라 그 뒤를 단위로 오인할 위험이 있어 이 표에만 좁힌다.
                if unit is None and used_merged_title:
                    unit = merged_table_local_unit(tbl)
                groups.setdefault(section_code, []).append((tbl, unit, sec_kind))
                continue
            # ★ 제목표/데이터표 분리 서식(2026-07-23, docs/qa/layer2_split_table_gap_2026-07-23.md):
            # 재무제표명('연 결 재 무 상 태 표')이 **데이터 없는 별도 표**로 떨어져 있고, 숫자와
            # 단위는 바로 뒤 데이터표에 있다(보험/증권 + 일반사 특정연도, 로더 done 중 2.9%가 0행).
            # 이 경우 다음 '분류되는 제목표' 전까지 스캔해 **첫 데이터표를 이 재무제표의 데이터로
            # 연결**한다. 정상 서식(위 branch)은 건드리지 않는 가산적 처리다.
            title_unit = declared_unit(tbl)   # 드물게 제목표가 단위를 보유
            for nxt in tbls[idx + 1:]:
                nxt_class = classify_statement_in_body_section(title_text_owned(nxt), include_sce=include_sce)
                if nxt_class is not None:
                    # R264 - the SCE data table printed under the NEXT statement's heading (한화투자증권
                    # 20200515000970: `라. 연결현금흐름표` heading sits between the SCE title table and
                    # the SCE data). It is the SCE data when its own content reads as an equity-changes
                    # table and as no BS/IS/CF.
                    if not (_R264_SCE_DATA_UNDER_NEXT_HEADING and stmt == "SCE"
                            and nxt_class in ("BS", "IS", "CF") and _table_has_data_rows(nxt) and _looks_like_equity_changes_header(nxt)
                            and not (_looks_like_balance_sheet(nxt) or _looks_like_income_statement(nxt)
                                     or _looks_like_cashflow(nxt))):
                        break   # 다음 재무제표 제목 도달 → 이 재무제표엔 데이터표 없음(보류)
                if _table_has_data_rows(nxt):
                    # ★R164 — 위 정상 서식 분기와 **같은 면제**를 여기에도 적용한다(같은
                    #   결함이 이 경로로도 들어온다: 표제표/데이터표가 분리된 SCE).
                    #   런북 요구사항 "두 call site 모두 배선" 에 해당 — 한쪽만 고치면
                    #   서식에 따라 여전히 유실된다(R158 때 한 경로만 고쳐 샌 전례).
                    if (_looks_like_appropriation(nxt)
                            and not (stmt == "SCE"
                                     and _looks_like_equity_changes_header(nxt))):
                        break              # 처분계산서 — 이 재무제표의 데이터가 아니다
                    # ★R127b(2026-09-15, 현대차증권 20180515002185 IS_C 실측) — R127 은
                    # "제목+데이터 한 표"만 가드했는데, 여기(제목표/데이터표 분리 서식)에도
                    # 같은 오염 경로가 있다: 각주 문장("...연결포괄손익계산서는...")이 본문
                    # 제목처럼 오분류돼(`classify_statement_in_body_section`은 텍스트 포함만
                    # 봄) title-only 취급되면, 이 forward-scan 이 그 다음 데이터표를 "이
                    # 재무제표의 데이터"로 잘못 연결한다 — 그 다음 표가 SCE(자본변동표
                    # 요약, "지배주주지분/비지배지분/자본총계")면 SCE 데이터가 IS 로 샌다.
                    # stmt=="SCE" 자신을 찾는 스캔은 건드리지 않는다(정상 목적).
                    if stmt != "SCE" and _looks_like_equity_changes_header(nxt):
                        continue           # 이 표는 SCE 데이터 — 계속 뒤에서 진짜 데이터를 찾는다
                    # ★R242 — R127b 의 BS 판. IS/CF 표제(각주 문장이 표제로 오분류된 경우 포함,
                    #   두산밥캣 20260514001068 의 '※ 연결 손익계산서… 환산시 적용환율' 표) 뒤 첫
                    #   데이터표가 재무상태표(자산·부채 총계)이고 IS/CF 내용이 아니면 그 표는 BS
                    #   데이터다. 연결 CF 에 BS 52행이 실리던 결함.
                    if (stmt in ("IS", "CF") and _looks_like_balance_sheet(nxt)
                            and not (_looks_like_cashflow(nxt) or _looks_like_income_statement(nxt))):
                        continue
                    # ★R194 — 거울: SCE 표제 뒤 첫 데이터표가 IS/CF 내용이면 SCE 데이터가 아니다.
                    #   (표제표 `연결자본변동표` 뒤에 손익계산서 표가 오고, 진짜 자본변동표는 그 뒤
                    #   두 번째 표제표 아래에 있다 — 디케이앤디 20190401005200.)
                    if stmt == "SCE" and _looks_like_income_or_cashflow_face(nxt):
                        continue
                    unit = title_unit if title_unit is not None else declared_unit(nxt)
                    groups.setdefault(section_code, []).append((nxt, unit, sec_kind))
                    break   # 첫 데이터표만 연결(재무제표 하나당 데이터표 하나)
    return groups


# 헤딩이 데이터표를 기다릴 수 있는 최대 요소 수. 실측 거리는 1칸 571 · 2칸 48 · 3칸 이상 0
# (`scripts/verify_legacy_detector.py`). 관측 최대의 2배를 상한으로 둔다.
_LEGACY_PENDING_SPAN = 4

# R404 switch: a statement title followed by one printed line per column period (`제 15 기 2014. 06. 30 현재`,
# `제 14 기 2013. 12. 31 현재`, `제 13 기 ...`) and a unit line (`(단위 : 원)`) before the table is 5 elements away
# (Biosolution 20140814000256 etc.: 3 period lines + unit + table > `_LEGACY_PENDING_SPAN`), so the whole table
# was dropped. Such printed period/unit lines carry no table, so they do not age the pending heading.
_R404_PERIOD_UNIT_LINE_NO_AGE = True
_R404_MAX_FREE_LINES = 6
_R404_PERIOD_UNIT_LINE_RE = re.compile(
    r"(?:제\d+(?:\([^)]*\))?기.{0,40}?(?:현재|까지)|[(（]단위[:：]?[^)）]{0,20}[)）])")
# R410 switch: the period line may close a parenthesised range (`제 16기 (당) 반기 (2014년 01월 01일부터 2014년 06월 30일
# 까지)`); the closing paren after `까지` made the fullmatch fail, so 4 such lines + unit line aged the heading out
# (Dynamic Design 20140828000793 and 3 amendments: consolidated/separate IS, SCE, CF all unloaded).
_R410_PERIOD_LINE_CLOSING_PAREN = True
if _R410_PERIOD_LINE_CLOSING_PAREN:
    _R404_PERIOD_UNIT_LINE_RE = re.compile(
        r"(?:제\d+(?:\([^)]*\))?기.{0,40}?(?:현재|까지)[)）]?|[(（]단위[:：]?[^)）]{0,20}[)）])")


def _is_period_or_unit_line(text_: str) -> bool:
    """True when the whole element is only a period marker (`제 15 기 2014. 06. 30 현재`) or a unit line."""
    t = re.sub(r"\s+", "", text_)
    return len(t) <= 70 and _R404_PERIOD_UNIT_LINE_RE.fullmatch(t) is not None


_LEGACY_NUM_HEAD_RE = re.compile(r"^\d{1,2}[.．)）]")


_R399_NOTE_ZONE_SUMMARY_HEADING = True   # R399 switch: '(1) 요약재무상태표' inside the notes zone is a note sub-title, not a statement heading
# R403-b switch: inside the notes zone a bare statement name ('현금흐름표' alone, no period, no 연결/별도) is a note
# sub-title, not a statement heading. It used to end the zone and open a separate statement: Polaris Office
# 20140530000498 note 33 '현금흐름표' → separate CF, its consolidated detail table read as separate CF (#573128~#573136).
_R403_NOTE_ZONE_BARE_NAME = True
_R403_BARE_STATEMENT_NAMES = frozenset({
    "재무상태표", "대차대조표", "포괄손익계산서", "손익계산서", "현금흐름표", "자본변동표"})
# R408 switch: the same note-zone rule also covers the 연결/별도-prefixed bare names. A note sentence such as
# '(1) 현금및현금성자산은 연결재무상태표와 연결현금흐름표상의 금액이 일치...' is split over SPANs, and each SPAN
# ('연결재무상태표', '연결현금흐름표') was read as a statement title: Jindo 20141128001083 note 28's adjustment
# table became a second consolidated CF table (#573224).
_R408_NOTE_ZONE_PREFIXED_BARE_NAME = True
if _R408_NOTE_ZONE_PREFIXED_BARE_NAME:
    _R403_BARE_STATEMENT_NAMES = _R403_BARE_STATEMENT_NAMES | frozenset(
        _p + _n for _p in ("연결", "별도") for _n in _R403_BARE_STATEMENT_NAMES)
# R409 switch: the R403-b rule also covers a bare statement name that carries a parenthesised note number
# ('(22) 현금흐름표', '(1) 재무상태표'). Entels 20140529000153 note (22)/(23) '현금흐름표' re-opened a separate CF
# and read the financial-asset tables after it (#573239-#573244); Segwoo Global 20140529000642 note 12 '(1) 재무상태표'
# read the equity-method summary table as a second separate BS (#573223).
_R409_NOTE_ZONE_NUMBERED_BARE_NAME = True
_R409_PAREN_NUMBER_RE = re.compile(r"^[(（]\d{1,3}[)）]")
_R399_PAREN_NUM_SUMMARY_RE = re.compile(r"^[(（]\d{1,2}[)）]요약")


_R397_NOTE_NUMBER_SIBLING_NOT_HEADING = True   # R397 switch: a bare statement name right after a number-only sibling inside the notes zone is a note title


def _preceded_by_number_only_sibling(el) -> bool:
    """True when the previous sibling element prints only an enumerator such as '22.' (R397)."""
    prev = el.getprevious()
    while prev is not None and not isinstance(prev.tag, str):
        prev = prev.getprevious()
    if prev is None:
        return False
    return re.fullmatch(r"\d{1,2}[.．)）]?", "".join(prev.itertext()).strip()) is not None


_R396_HEADING_CHILDREN_FREE = True   # R396 switch: spans nested in the heading element do not age the pending heading
_R396_FS_HEADING_WITHOUT_ETC = True  # R396 switch: R383 also takes the bare '2. 재무제표' heading
# R541: '가. 연 결' + '재 무 상 태 표' split over two SPANs. The paragraph reads as the consolidated statement, then its
# second SPAN alone read as the separate one and the consolidated table was loaded as separate (부국증권 20140829001504).
_R541_FRAGMENT_KEEPS_PARENT_HEADING = True
# R541-c: '2. 재무제표' after '(5) 연결재무제표에 대한 주석' did not close the note zone, so R409 dropped the separate
# '(2) 포괄손익계산서' / '(3) 자본변동표' / '(4) 현금흐름표' (SBI인베스트먼트 20140829001544).
_R541_FS_HEADING_ENDS_NOTE_ZONE = True
_R392_HEADLESS_SCE_CONTINUATION = True   # R392 switch (measurement: off = the old one-table-per-heading walk)


def _detect_legacy_body_statement_tables(root, fin_type: str,
                                         include_sce: bool) -> dict[str, list[tuple]]:
    """구형 레이아웃(`XI. 재무제표 등`)에서 본문 재무제표 표를 찾는다 (2026-08-04).

    ── 왜 별도 경로인가 ──────────────────────────────────────────────────────
    2015+ 서식은 `2.연결재무제표`/`4.재무제표` SECTION-2 가 ①본문임을 보장하고 ②basis 를
    알려준다. 구형 서식에는 그 구획이 없다 — **재무제표와 주석이 한 섹션에 같이 산다.**
    실측 문서순서(20141128001023, 글로본 2015H1):

        [연결 BS 제목표][연결 BS 데이터] … [연결 CF 데이터]
        <P>연결재무제표에 대한 주석          ← 여기부터 주석표 150여 개
        [재무상태표 제목표][별도 BS 데이터] … [별도 CF 데이터]
        <P>별도재무제표에 대한 주석

    그래서 섹션 경계는 아무것도 걸러주지 못하고, **표제 헤딩이 유일한 판별 근거**다.
    판별은 `classify_legacy_statement_heading`(앵커 5조건)에 두고, 여기서는 그 헤딩을
    문서순서로 따라가며 **헤딩 다음 첫 데이터표 하나**만 연결한다.

    ── 실측 근거 (2026-08-04, 2015+ 계층2 공백 189건 전수 원문 파싱) ─────────
    · 공백 189건 중 **본문 섹션이 아예 없는 문서 109건** → 그중 87건이 `XI. 재무제표 등` 보유
    · 앵커가 고른 표의 시퀀스는 전부 정상 재무제표 조합이고 **주석표 채택 0건**:
        con.BS→con.IS→con.CF→sep.BS→sep.IS→sep.CF  40건
        sep.BS→sep.IS→sep.CF                        18건 (연결 미작성사)
        con.BS→con.IS→con.IS→con.CF→sep…            15건 (손익계산서+포괄손익계산서 2표 서식)
    · 나머지 22건은 이 섹션 자체가 없다(감사보고서 첨부 서식 · 웅진 계열 XML 절단) — 대상 아님

    ── 안전장치 ──────────────────────────────────────────────────────────────
    1. 이 함수는 본문 섹션이 **하나도 없을 때만** 호출된다(호출측 가드) → 기존 문서 무영향.
    2. 주석 마커(`연결재무제표에 대한 주석`)를 만나면 수집 상태를 **해제**한다. 헤딩 앵커가
       이미 주석을 떨구지만, 구조 신호를 하나 더 둔다(과거 사고 비용이 컸다).
    3. 헤딩 하나당 데이터표 **하나**만 취한다(2015+ 경로의 '제목표/데이터표 분리 서식'과
       같은 규약). 대기는 `_LEGACY_PENDING_SPAN` 요소 안에서만 유효하다 — 실측 거리는
       **1칸 571건 · 2칸 48건 · 그 이상 0건**이라, 멀리 떨어진 표를 끌어오는 것은
       구조가 아니라 추측이다(그런 헤딩은 데이터표 없이 끝난 것으로 보고 버린다).
    4. 단위는 `declared_unit` 규약 그대로 — 못 찾으면 None 으로 두고 계층2 가 보류한다.

    반환 계약은 `_detect_body_statement_tables` 와 동일:
    {section_code: [(table_elem, unit, section_kind), ...]}.
    section_kind 는 **실제 귀속 섹션**이어야 감사에 쓸 수 있으므로, 아래 두 컨테이너 중
    실제로 매칭된 쪽의 표제를 그대로 쓴다(`SEC_LEGACY_FS`로 못 찾으면 폴백한 쪽).
    """
    elements = iter_section_elements(root, SEC_LEGACY_FS)
    section_kind = SEC_LEGACY_FS
    if not elements:
        # R69(2026-09-05) — `SEC_LEGACY_APPENDIX` 주석 참고. "재무제표등"이 있으면 그걸
        # 그대로 쓰고(이 분기 자체가 안 타 기존 동작 100% 무변경), 없을 때만 시도한다.
        elements = iter_section_elements(root, SEC_LEGACY_APPENDIX)
        section_kind = SEC_LEGACY_APPENDIX
        if not elements:
            # R380 — an attached-audit-report document (`[첨부정정]사업보고서`): the statements
            # sit directly under the `(첨부)재무제표` / `(첨부)연결재무제표` SECTION-1 and the
            # notes start at the next SECTION-2, so the same heading -> first-data-table walk
            # below applies. Only reached when both legacy containers are absent.
            sep_elements = iter_section_elements(root, SEC_AUDIT_ATTACH_SEP)
            consol_elements = iter_section_elements(root, SEC_AUDIT_ATTACH_CONSOL)
            elements = sep_elements + consol_elements
            section_kind = SEC_AUDIT_ATTACH_SEP if sep_elements else SEC_AUDIT_ATTACH_CONSOL
            if not elements:
                return {}

    groups: dict[str, list[tuple]] = {}
    pending: tuple[str, str] | None = None   # (basis, stmt) — 데이터표를 기다리는 헤딩
    pending_unit: int | None = None
    pending_age = 0
    pending_free = 0                          # R404 - period/unit lines seen since the pending heading
    pending_el = None                         # R396 - element that set the pending heading
    pending_fs_etc = False                   # R383 - pending came from a bare '2. 재무제표 등' heading
    in_note_zone = False                     # R386 - between a notes marker and the next un-numbered statement heading
    sce_tail: str | None = None              # R392 - basis of an SCE table just taken, nothing but tables since

    for tag, el in elements:
        text_ = " ".join("".join(el.itertext()).split())
        if text_ and tag != "TABLE" and sce_tail is not None:
            sce_tail = None                   # R392 - any printed text between tables ends the continuation window

        # R101(2026-09-13) — 내용 없는 요소(순수 장식용 빈 SPAN 등)는 나이를 안 먹인다.
        # SBI인베스트먼트(20120329001048) 실측: 헤딩과 데이터표 사이에 빈 SPAN 5개가
        # 끼어있어(문서 작성툴의 장식용 잔재로 보임) 원래 거리(3~4)가 8로 부풀려져
        # `_LEGACY_PENDING_SPAN` 을 초과, 진짜 데이터표를 놓쳤다. 빈 요소는 정보가
        # 없으므로 "헤딩에서 멀어졌다"는 신호가 아니다 — 내용 있는 형제(TABLE 포함)만
        # 센다. 기존 실측 분포("1칸 571건·2칸 48건")는 대부분 빈 형제가 거의 없는
        # 문서라 이 변경으로 달라지지 않는다(전수 회귀 테스트로 확인).
        if (pending is not None and _R404_PERIOD_UNIT_LINE_NO_AGE and tag != "TABLE" and text_
                and pending_free < _R404_MAX_FREE_LINES and _is_period_or_unit_line(text_)):
            pending_free += 1                 # R404 - a printed period / unit line between title and table does not age the heading
        elif (pending is not None and (text_ or tag == "TABLE")
                and not (_R396_HEADING_CHILDREN_FREE and pending_el is not None and tag != "TABLE"
                         and any(a is pending_el for a in el.iterancestors()))):
            pending_age += 1
            if pending_age > _LEGACY_PENDING_SPAN:
                pending = None                # 데이터표 없이 끝난 헤딩 — 멀리서 끌어오지 않는다
                pending_unit = None
                pending_fs_etc = False

        if (_R402_SINGLE_CELL_SCE and tag == "TABLE" and pending is not None and pending[1] == "SCE"
                and not _table_has_data_rows(el)):
            _syn = expand_single_cell_sce_table(el)
            if _syn is not None:              # R402 - replace in the tree so siblings (unit lookup) stay put
                _syn.tail = el.tail
                el.getparent().replace(el, _syn)
                el = _syn
        if tag == "TABLE" and _table_has_data_rows(el):
            if pending is None:
                # R392 - a second physical SCE table printed right after the first with no heading of
                # its own (Yuanta 20141114000904: FY2012 block, then the FY2013/FY2014 blocks). Only a
                # table that repeats the equity-component column names continues the SCE group.
                if (_R392_HEADLESS_SCE_CONTINUATION and sce_tail is not None
                        and _looks_like_equity_changes_header(el)):
                    _code = SECTION_CODE_OF[(sce_tail, "SCE")]
                    groups.setdefault(_code, []).append(
                        (el, declared_unit(el) or groups[_code][-1][1], section_kind))
                else:
                    sce_tail = None
                continue                      # 관장 헤딩 없는 데이터표 = 주석표 → 취하지 않음
            basis, stmt = pending
            if pending_fs_etc:
                # R383 - the heading names no statement, so the table itself must read as a balance
                # sheet (totals rows) and not as an income statement; otherwise it is not taken.
                pending_fs_etc = False
                if not (_balance_sheet_by_compact_totals(el) and not _looks_like_income_statement(el)):
                    pending = None
                    pending_unit = None
                    continue
            if basis == "consolidated" and fin_type == "B":
                pending = None                # 연결 없는 기업의 연결 표 무시(2015+ 경로와 동일)
                continue
            unit = pending_unit if pending_unit is not None else declared_unit(el)
            groups.setdefault(SECTION_CODE_OF[(basis, stmt)], []).append(
                (el, unit, section_kind))
            sce_tail = basis if stmt == "SCE" else None
            pending = None
            pending_unit = None
            continue

        # R102(2026-09-13) — 헤딩판정을 주석마커판정보다 **먼저** 본다. SBI인베스트먼트
        # (20120329001048) 실측: 별도 BS 표제가 "(5) 연결재무제표에 대한 주석-...(다른
        # 주석 참조 안내)..." 로 시작하는 같은 요소 끝에 이어붙어 있어, 예전 순서
        # (주석마커 먼저)로는 `is_legacy_note_marker`가 맨 앞 문구만 보고 곧장 걸려
        # 뒤쪽 진짜 헤딩을 검사조차 못 했다. `classify_legacy_statement_heading`은
        # R101 꼬리표제 폴백도 **B형(명칭 단독)만** 인정하는 엄격한 판정이라(오탐
        # 위험 낮음), 먼저 시도해서 성공하면 그걸 우선한다 — 실패하면(=진짜 순수
        # 주석전환 문구뿐이면) 기존대로 주석마커 검사로 넘어간다(회귀 없음, 순서만
        # 바뀜 — 두 판정이 동시에 참일 수 없는 상호배타적 문자열 집합은 아니지만
        # `classify_legacy_statement_heading`의 엄격함이 안전판 역할).
        head = classify_legacy_statement_heading(
            text_, include_sce=include_sce, allow_numbered=not in_note_zone)
        if head is None and not in_note_zone:
            # R400 - `1. 분기재무상태표` (period-numbered title before the notes). Taken only when
            # that statement has not been read yet; afterwards the same shape is a note title.
            _dot = classify_legacy_statement_heading(
                text_, include_sce=include_sce, allow_numbered=True, allow_numbered_dot=True)
            if _dot is not None and SECTION_CODE_OF[_dot] not in groups:
                head = _dot
        if (head is not None and _R397_NOTE_NUMBER_SIBLING_NOT_HEADING and in_note_zone
                and tag != "TABLE" and _preceded_by_number_only_sibling(el)):
            head = None                       # R397 - '22.' + '현금흐름표' split over two SPANs = a numbered note title
        if (head is not None and _R399_NOTE_ZONE_SUMMARY_HEADING and in_note_zone
                and _R399_PAREN_NUM_SUMMARY_RE.match(re.sub(r"\s+", "", text_))):
            head = None                       # R399 - e.g. merger note '(1) 요약재무상태표 -' (Tovis 20140530001276)
        if (head is not None and _R403_NOTE_ZONE_BARE_NAME and in_note_zone and tag != "TABLE"
                and re.sub(r"\s+", "", text_) in _R403_BARE_STATEMENT_NAMES):
            head = None                       # R403-b - a bare statement name inside the notes is a note sub-title
        if (head is not None and _R409_NOTE_ZONE_NUMBERED_BARE_NAME and in_note_zone and tag != "TABLE"
                and _R409_PAREN_NUMBER_RE.sub("", re.sub(r"\s+", "", text_), count=1) in _R403_BARE_STATEMENT_NAMES):
            head = None                       # R409 - '(22) 현금흐름표' / '(1) 재무상태표' inside the notes is a numbered note sub-title
        if (head is not None and _R541_FRAGMENT_KEEPS_PARENT_HEADING and pending is not None and pending_el is not None
                and tag != "TABLE" and head[1] == pending[1] and head[0] != pending[0]
                and any(a is pending_el for a in el.iterancestors())):
            continue                          # R541 - '재무상태표' is a fragment of the parent's '연결 재무상태표'
        if head is not None:
            in_note_zone = False if not _LEGACY_NUM_HEAD_RE.match(re.sub(r'\s+', '', text_)) else in_note_zone
            pending = head
            pending_el = el
            pending_age = 0
            pending_free = 0
            pending_fs_etc = False
            # 헤딩이 표(제목표)면 그 표가 단위를 들고 있을 수 있다(A형 '… (단위 : 원)').
            pending_unit = declared_unit(el) if tag == "TABLE" else None
            continue

        # R383 - an old insurer layout prints the separate balance sheet under the bare section
        # heading '2. 재무제표 등' (+ a period table) with no '재무상태표' title; its IS/CF carry
        # titles. Only when no separate BS was read yet; the table guard above does the rest.
        if (_R383_LEGACY_FS_ETC_HEADING_BS and tag != "TABLE"
                and re.fullmatch(r"\d+\.재무제표" + ("(?:등)?" if _R396_FS_HEADING_WITHOUT_ETC else "등"), re.sub(r"\s+", "", text_))
                and not groups.get(SECTION_CODE_OF[("separate", "BS")])):
            pending = ("separate", "BS")
            pending_age = 0
            pending_unit = None
            pending_fs_etc = True
            if _R541_FS_HEADING_ENDS_NOTE_ZONE:
                in_note_zone = False          # R541-c - the separate section starts: '(2) 포괄손익계산서' below is a title, not a note
            continue

        if is_legacy_note_marker(text_):
            pending = None                    # 주석 구간 진입 — 대기 중 헤딩도 버린다
            pending_unit = None
            pending_fs_etc = False
            in_note_zone = True
            continue

    return groups


def declared_unit(tbl) -> int | None:
    """표가 **자기 단위를 명시 선언**한 경우만 그 배수를 반환. 없으면 None(추측 금지).

    허용하는 선언 위치 — 둘 다 **그 표 소유**라 추측이 아니다:
      1) 표제(직전 형제) — 예 '연결 재무상태표 제33기 … (단위 : 백만원)'
      2) 표 자신의 첫 행 — 단위를 표 안 첫 줄에 쓰는 서식

      3) 요약재무정보 서식의 제목·기간 클러스터(2026-07-24): [제목][기간][회사명·단위] 를
         별도 <P>/표 로 분리하고 데이터표 직전은 빈 요소인 서식(시큐센 2018 등). 데이터표에서
         뒤로 훑되 **재무제표명(제목)을 가진 형제를 만나면 멈춘다** — 그게 이 statement 의 경계라
         남의 표 단위를 넘어가지 않는다(아래 ★엘브이엠씨 회귀를 구조적으로 회피).

    ★ 의도적으로 **하지 않는** 것(구 `_detect_unit_near_table` 이 하던 추측):
      · 재무제표명 형제를 넘어 무제한 거슬러 스캔 — 남의 표 단위를 주워온다
        (엘브이엠씨 2019: USD 기준 BS 표가 4형제 앞 '연결현금흐름표 단위:백만원' 을 주워
         ×10⁶ → 자산총계 586조). ⟹ (3)은 **재무제표명 경계에서 정지**해 이걸 막는다.
      · 못 찾으면 원(1)으로 가정 — DB손해보험 별도 BS 가 ×10⁶ 오염된 경로의 사촌
    선언이 없으면 **보류**(호출측이 스킵)한다. 결측 > 오염.
    """
    txt = declaration_text(tbl)
    return detect_unit_declaration(txt) if txt else None


# R513 (2027-01-01): inside the notes a sentence that mentions a statement ('36. 현금흐름표(1) … 현금흐름의 내용은 다음과
# 같습니다(단위:천원).', '리스와 관련해 재무상태표에 인식된 금액은 다음과 같습니다(단위: 백만원)') is the caption of the table below it,
# not the heading of another statement. With an empty <P></P> between the two the unit lookback stopped there.
_R513_NOTE_SENTENCE_NAMES_STATEMENT = True


def _is_statement_boundary(el, txt: str, note: bool) -> bool:
    """True when the sibling `el` (text `txt`) names a statement, i.e. the unit lookback must not cross it.
    `note`: the table is a note table, where a prose paragraph naming a statement is an ordinary caption (R513).
    A bare statement heading ('연결현금흐름표 제33기 (단위:백만원)') and a TABLE stay boundaries everywhere."""
    if not any(p.search(txt) for p, _ in _STMT_TITLE):
        return False
    return not (note and _R513_NOTE_SENTENCE_NAMES_STATEMENT and el.tag != "TABLE"
                and statement_name_followed_by_prose(txt))


def declaration_text(tbl, *, note: bool = False) -> str | None:
    """표가 **자기 소유로** 들고 있는 단위 선언의 **원문 텍스트**. 위치 규칙은 위와 동일.
    `note=True`(주석 표)는 R513 을 적용한다 — `_is_statement_boundary`.

    `declared_unit` 이 이 함수 위에 있다 — 위치 탐색을 한 곳에만 두기 위한 것이다.
    감사 도구(`scripts/audit_unit_declarations.py`)도 이것을 import 해서 같은 위치를 본다.

    ★ 금액 선언만 찾지 않는다(2026-07-31 F1). 종전에는 `detect_unit_declaration` 이 None 인
      위치를 '선언 없음'으로 보고 다음 위치로 넘어갔다. 그래서 표제가 '(단위 : 주)' 인 표가
      뒤쪽 메타 형제의 '(단위 : 천원)' 을 주워 **주식수를 ×1,000** 할 수 있었다.
      이제는 **가장 가까운 유효 선언에서 멈춘다** — 금액 여부는 그 다음 문제다.
    """
    # 직전 형제(표제)의 **잘리지 않은 전체 텍스트**로 단위 탐지. title_text 는 분류용이라 200자
    # 절단이 있어 긴 안내문+제목이 한 <P> 로 붙은 서식(지노믹트리 2016: '…감사받지 않았습니다.
    # 가.재무상태표 제17기…현재 (단위:원)' 260자)에서 끝의 단위를 놓친다. immediate sibling 은
    # 이 표 소유라 전체를 봐도 남의 단위가 아니다.
    prev0 = tbl.getprevious()
    if prev0 is not None:
        t = " ".join("".join(prev0.itertext()).split())
        if detect_unit_tokens(t):
            return t
    first_tr = next(iter(table_direct_rows(tbl)), None)
    if first_tr is not None:
        t = "".join(first_tr.itertext())
        if detect_unit_tokens(t):
            return t
    # (3) 요약재무정보: 제목·기간 클러스터의 메타 형제에서 단위 획득(재무제표명 경계에서 정지).
    # ★range 3→6(T4 M3, 2026-08-16): 아래 `_is_bare_structural_marker` 스킵이 반복(최대
    # 2단)될 수 있어 원래 한도로는 그 뒤의 진짜 선언에 못 닿는 사례가 있었다(§5-7-1 실측).
    prev = tbl.getprevious()
    for _ in range(6):
        if prev is None:
            break
        t = " ".join("".join(prev.itertext()).split())
        if _is_bare_structural_marker(t):
            prev = prev.getprevious()  # 같은 재무제표 표제의 되풀이일 뿐 — 경계 아님(T4 M3)
            continue
        if _is_statement_boundary(prev, t, note):
            break                      # 재무제표명(제목) 도달 = 경계 — 남의 표로 안 넘어감
        if detect_unit_tokens(t):
            return t
        if not _is_metadata_only(t):
            break                       # 라벨있는 비메타(데이터표 등) — 정지
        prev = prev.getprevious()
    return None


# ── R4-2 병합표 내부 단위 (2026-08-05) ───────────────────────────────────────
_MERGED_HEADER_LABELS = ("과목", "계정과목", "계정명")


def merged_table_local_unit(tbl) -> int | None:
    """'제목+데이터 병합 표'(`statement_titles.owned_merged_title` 로 확정된 표) 안,
    헤더행 이전 메타행들에서 단위 배수를 찾는다.

    `declared_unit`(직전 형제 / 표 첫 행만 봄)이 이런 표에서 단위를 못 찾는 이유는 단위가
    **표 안쪽(제목 다음 2~5번째 행)** 에 있기 때문이다(실측 특수건설 20151116001903·
    팬엔터테인먼트 20181114002948: "회사명 : … (단위 : 원)" 행이 헤더 바로 위에 옴).

    ★★ 호출측 필수 조건 — `owned_merged_title(tbl)` 이 이 표의 첫 행을 재무제표명으로
    이미 확정했을 때만 호출할 것(trs[0]을 무조건 제목행으로 보고 건너뛴다). 그 확정 없이
    일반 표에 걸면 첫 행이 이미 헤더/데이터일 수 있어 데이터를 단위로 오인할 위험이 있다.

    헤더행("과목"/"계정명" 등)에 도달하면 멈춘다 — 그 뒤는 데이터이므로 스캔하지 않는다.
    """
    return _merged_local_unit_and_text(tbl)[0]


def _merged_local_unit_and_text(tbl) -> tuple[int | None, str | None]:
    """`merged_table_local_unit` 본체 — 단위 배수와 그 근거 행 텍스트를 함께 돌려준다."""
    trs = table_direct_rows(tbl)
    for tr in trs[1:]:                       # trs[0] = 제목행(owned_merged_title 이 확정) — 스킵
        txt = " ".join("".join(tr.itertext()).split())
        compact = re.sub(r"\s+", "", txt)
        if compact in _MERGED_HEADER_LABELS:
            break                            # 헤더 도달 — 그 뒤는 데이터, 더 스캔하지 않는다
        unit = detect_unit_declaration(txt)
        if unit is not None:
            return unit, txt
    return None, None


# 상속 탐색에서 **건너뛰어도 되는 것**은 두 가지뿐이다(사용자 결정 D1, 2026-07-31).
_INHERIT_SPAN = 6


def inherited_declaration_text(tbl, *, note: bool = False) -> str | None:
    """앞선 **'선언 전용 표'** 의 단위 선언을 상속한다. 그 외에는 아무것도 주워오지 않는다.
    `note=True`(주석 표)는 R513 을 적용한다 — `_is_statement_boundary`.

    왜 필요한가 — 원문 실측 서식(20230515001080 `8. 범주별 금융상품`):

        <P>     (1) … 범주별 금융상품의 내역은 다음과 같습니다.<당분기말>
        <TABLE> (단위: 천원)      ← 데이터 없는 **선언 전용 표**
        <TABLE> [자산 데이터표]    ← 직전 형제가 선언표 → declaration_text 가 잡는다
        <P>     (빈 요소)
        <TABLE> [부채 데이터표]    ← ★여기서 단위를 잃었다(콤마금액 27~29 셀)

    같은 선언이 관장하는 **두 번째 데이터표부터** 단위가 끊긴다. 미선언 데이터표 셀의 53%
    (전수 환산 약 4.9M 셀)가 이 모양이다(`docs/qa/undeclared_bucket_profile_2026-07-31.md`).

    ★ 상속을 '선언 전용 표'로만 한정하는 이유 — 상속은 본질적으로 추측이라, 근거를 **원문
      구조 사실**로 좁혀야 안전하다. 다음 셋을 지킨다:
        · 건너뛸 수 있는 것 = **빈 요소** 와 **데이터표**(같은 선언 아래 형제들)뿐
        · 텍스트가 있는 요소(<P> 문장·제목·재무제표명)를 만나면 **즉시 정지** — 새 소항목의
          시작이기 때문이다. 실측 반례(20230512001205)가 여기서 걸린다: '(단위 : 원/주)'
          선언표 뒤 데이터표 다음에 **주식 적수 표**가 오는데, 그 사이에 설명 <P> 가 있어
          상속이 발동하지 않는다(발동했다면 주식수에 금액 단위가 붙을 뻔했다).
        · 받아들이는 것 = **데이터행이 없고 유효 선언이 있는 표**뿐
      비금액 열 차단(units.py)은 상속된 단위에도 그대로 적용되고, 상속으로 채운 값은
      `unit_source='inherited'` 로 표시돼 계층3 이 구분할 수 있다.
    """
    prev = tbl.getprevious()
    for _ in range(_INHERIT_SPAN):
        if prev is None:
            return None
        tag = prev.tag.upper() if isinstance(prev.tag, str) else ""
        txt = " ".join("".join(prev.itertext()).split())
        if tag == "TABLE":
            if _table_has_data_rows(prev):
                prev = prev.getprevious()   # 같은 선언 아래 형제 데이터표 — 건너뛴다
                continue
            if detect_unit_tokens(txt):
                return txt                  # ★선언 전용 표 — 여기서만 상속한다
            return None                     # 데이터도 선언도 없는 표 → 근거 없음
        if txt:
            if _is_bare_structural_marker(txt):
                prev = prev.getprevious()  # 같은 재무제표 표제의 되풀이일 뿐 — 경계 아님(T4 M3,
                continue                   # 2026-08-16, `_is_bare_structural_marker` docstring)
            # 텍스트가 있는 요소에서 멈춘다. 단 **그 요소 자신이 선언을 가지면** 그것이 이
            # 항목의 선언이다(사용자 결정 D1 보완, 2026-07-31) — 실측 서식:
            #   <P> (2) 담보로 제공된 자산 … 다음과 같습니다. (단위: 천원)
            #   <TABLE> [데이터표A]      <P>(빈)      <TABLE> [데이터표B] ← B 가 상속
            # 항목 내 관장 선언의 **94%가 이 모양**이다(표본 400 filing: 문단 667표/21,268셀
            # vs 선언전용표 68표/1,316셀). 새 소항목은 자기 문단을 가지므로 경계는 유지된다.
            if _is_statement_boundary(prev, txt, note):
                return None                # ★재무제표명은 예외 — 남의 statement 경계다
                                            #   (엘브이엠씨 2019: USD 표가 앞 '연결현금흐름표
                                            #    단위:백만원' 을 주워 자산총계 586조가 된 사고)
            return txt if detect_unit_tokens(txt) else None
        prev = prev.getprevious()            # 빈 요소만 건너뛴다
    return None


# ── 문서 전체 기본 단위 (2026-08-05, 사용자 결정) ───────────────────────────
# '재무제표_직접작성' 수기입력 서식은 본문(BS/IS/SCE/CF) 표 자체에 단위를 아예 재선언하지
# 않는 경우가 있다(실측 이엘피 20160330001530·20160513002038, 인카금융서비스
# 20170516000038, 윙스풋 20210517000207 — 4건 전부 로컬 선언 0건). `declaration_text`·
# `inherited_declaration_text` 는 이 표들의 **직전 형제**만 보므로 근거가 없어 스킵된다.
#
# 이건 statement 경계를 넘는 상속(엘브이엠씨 사고의 그 패턴)이 아니라 **문서 전체 공통
# 기본값**이다 — 근거는 magnitude 추론이 아니라 문서 안의 **명시 텍스트 선언 두 곳뿐**:
#   ① '요약재무정보' 섹션 데이터표의 단위 선언(본문과 같은 회사·같은 기간 수치가 그대로
#      반복되므로 같은 단위임이 구조적으로 보장된다 — 실측 이엘피: 유동자산 12,744,686,267
#      이 요약표·본문표에 동일하게 나타남).
#   ② 회계정책 주석의 '표시통화 … 원(KRW)/원화' 문구(재무제표 작성기준 절, 실측
#      인카금융서비스·윙스풋).
# 호출측(`_emit_section_lines`/`_emit_sce_lines`)은 그 표 **자신에게 이미 통화 선언이
# 있으면**(FX_ONLY 등) 여기까지 오지 않는다 — 그래서 엘브이엠씨류(표마다 통화가 다른 문서)
# 사고를 재현하지 않는다: 그 사고는 '다른 표의 선언을 넘겨받는' 경우였고, 여기는 '어느 표도
# 아무것도 선언 안 했을 때 문서 공통 선언을 쓰는' 경우다.
_SUMMARY_SECTION_RE = re.compile(r"요약재무정보")
_PRESENTATION_CCY_RE = re.compile(r"표시통화.{0,40}(원화|원\s*[\(（]\s*KRW\s*[\)）])",
                                  re.IGNORECASE)


def _first_declared_unit_in_section(sec2) -> tuple[int | None, str | None]:
    """이 SECTION-2 하나 안의 TABLE 을 문서순으로 훑어 첫 단위선언을 찾는다(R4-2
    pending-text 구조 그대로, 제목 필터 없이 임의의 SECTION-2 에 재사용 가능하게
    일반화 — `document_default_unit()`/`nearest_section_default_unit()` 공용).

    데이터 없는 표(단위 전용·연결범위 등)를 만나면 그 단위 선언을 **기억해두고**
    (pending), 데이터 표 자신에게 선언이 없을 때 최후 수단으로 그걸 쓴다 — 표별
    인접성이 아니라 섹션 전체가 근거다(실측 포시에스 20171114002836).
    """
    pending_text: str | None = None
    for tbl in sec2.iter("TABLE"):
        if not _table_has_data_rows(tbl):
            txt = " ".join("".join(tbl.itertext()).split())
            if detect_unit_tokens(txt):
                pending_text = txt
            continue
        unit = declared_unit(tbl)
        decl_text = declaration_text(tbl)
        if unit is None and owned_merged_title(tbl, include_sce=True) is not None:
            # R253 - a handwritten statement table (title + data in one TABLE) declares its unit inside
            # its own meta rows; that declaration is the section's first one for sibling tables
            # that declare none (특수건설 20151116001903: BS/IS declare 원, SCE/CF none).
            unit, decl_text = _merged_local_unit_and_text(tbl)
        if unit is None and pending_text is not None:
            unit = detect_unit_declaration(pending_text)
            decl_text = pending_text
        if unit is not None:
            return unit, decl_text
    return None, None


def document_default_unit(root) -> tuple[int | None, str | None]:
    """본문 표에 로컬 단위 선언이 전혀 없을 때 쓰는 **문서 전체 기본 단위**.

    반환 (multiplier, 근거 원문). 못 찾으면 (None, None) — 여전히 추측하지 않는다.

    ★2026-08-05(R4-2) — 요약재무정보 섹션 안에서 **단위 선언 표와 데이터 표가 붙어있지
    않을 수 있다**(실측 포시에스 20171114002836: [단위선언 표 "(단위:원)"] → [연결범위
    표(데이터 없음, 단위선언도 없음)] → [실제 데이터 표] 순서라, 데이터 표의 "직전 형제"
    는 연결범위 표라 종전 로직(`declared_unit(tbl)`, 직전 형제/표 첫 행만 봄)이 단위선언
    표를 못 찾았다). 이 섹션은 R4-1 원칙상 이미 "**문서 전체 단일 단위**"로 취급하므로,
    데이터 없는 표를 만나면 그 단위 선언을 **기억해두고**(pending), 데이터 표 자신에게
    선언이 없을 때 최후 수단으로 그걸 쓴다 — 표별 인접성이 아니라 섹션 전체가 근거다.

    ★R67(2026-09-03, `docs/plans/std_v3_kgaap_interim_consolidated_stale_annual_
    reprint_design_2026-09-02.md` §12) — 이 문서 전체 기본값은 "요약재무정보" 표
    자신에게는 정당해도, **그 표가 인쇄하는 숫자 자릿수(이미 배수로 나눈 압축표기)와
    실제 재무제표 본문 표(원단위 그대로)가 다를 수 있다** — "같은 진짜 값을 가리킨다"는
    것과 "같은 배수를 곱해야 원래 자릿수가 나온다"는 것은 별개다(실측 00240857:
    요약재무정보 표는 "매출액 10,859,787"(천원 단위, 사람이 읽는 압축표기)인데, 정작
    당해 손익계산서 본문 표는 이미 "10,859,787,838"(원 단위, 압축 없는 원 자릿수)을
    그대로 인쇄해놓고 그 표 자신의 로컬 단위선언만 공란이었다 — 여기 요약재무정보의
    배수(×1000)를 곱하면 1000배 부풀려진다). 이 함수는 여전히 "어느 표에도 국지적
    단위가 전혀 없을 때"의 최후 수단으로 남지만, 호출측은 이 함수보다 **먼저**
    `nearest_section_default_unit()`(그 표 자신이 속한 "재무제표"/"연결재무제표"
    SECTION-2 안의 다른 표 선언)을 시도해야 한다 — 그쪽이 인쇄 관행을 공유할
    가능성이 훨씬 높다.
    """
    for sec2 in root.iter("SECTION-2"):
        title_el = sec2.find("TITLE")
        if title_el is None:
            continue
        if not _SUMMARY_SECTION_RE.search("".join(title_el.itertext())):
            continue
        result = _first_declared_unit_in_section(sec2)
        if result[0] is not None:
            return result
        break  # 요약재무정보 섹션은 문서에 하나뿐 — 못 찾았으면 ②로 넘어간다

    for p in root.iter("P"):
        txt = " ".join("".join(p.itertext()).split())
        if _PRESENTATION_CCY_RE.search(txt):
            return 1, txt[:200]
    return None, None


def nearest_section_default_unit(tbl, cache: dict) -> tuple[int | None, str | None]:
    """R67(2026-09-03) — `document_default_unit()`("요약재무정보" 섹션, 구조적으로
    멀고 다른 인쇄관행일 수 있음, 위 docstring 참고)로 가기 **전에** 먼저 시도할
    더 안전한 폴백: 이 표 자신이 속한 SECTION-2("재무제표"/"연결재무제표" 등, 임의의
    제목) 안에 있는 **다른** 표의 단위선언을 문서순으로 찾는다 — 같은 챕터 안이라
    같은 인쇄 관행(원 vs 천원)을 공유할 가능성이 훨씬 높다(실측 00240857: 로컬선언이
    공란인 손익계산서 표와 같은 "4. 재무제표" 섹션 뒤쪽에 "(단위 : 원)" 선언이 이미
    15회+ 존재).

    `cache`: 문서 하나 처리 중 SECTION-2 당 한 번만 스캔하도록 호출측이 들고 있는
    dict(빈 dict로 시작, 이 함수가 채워나간다) — 여러 표가 같은 섹션에 속하면 재사용된다.
    ★키는 `id(sec2)`가 **아니라 `sec2` 원소 자체**를 쓴다 — `iterancestors()`가 매 호출마다
    새 프록시 객체를 만드는데, 그 객체를 dict에 안 붙잡아두면(=값이 아니라 `id()`만 저장)
    가비지 컬렉션 후 다른 원소가 같은 주소를 재사용해 **다른 SECTION-2인데 캐시 히트되는**
    조용한 오탐이 날 수 있다(회귀테스트로 발견 — `test_nearest_section_default_unit_cache_
    reused_per_section`). lxml `_Element`는 밑단 C 노드 기준으로 `__hash__`/`__eq__`가
    안정적이라 원소 자체를 키로 쓰면 이 문제가 없다.
    """
    sec2 = next(tbl.iterancestors("SECTION-2"), None)
    if sec2 is None:
        return None, None
    if sec2 not in cache:
        cache[sec2] = _first_declared_unit_in_section(sec2)
    return cache[sec2]


_HANGUL_RE = re.compile(r"[가-힣]")


# 실제 금액 표기 = 콤마 3자리 그룹('55,102,004,323', '(1,234)'). DART 재무제표 금액은 항상
# 콤마 구분이라, 이 패턴이 '금액이 있는 데이터행'과 '날짜만 있는 표제행'을 가른다.
_AMOUNT_CELL_RE = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})+\)?$")


def _table_has_data_rows(tbl, minimum: int = 2) -> int:
    """표에 **실제 금액**을 가진 직접 데이터행이 minimum 개 이상인지(표제표·stub·wrapper 배제).

    ★ 두 가지를 모두 지켜야 한다(각각 실측 사고에서 나옴):

    1) **직접 행만** 센다(`.//TR` 금지) — 깨진 XML(</TABLE> 누락)에서 wrapper 가 문서 전체를
       품으면 `.//TR` 은 수천 행을 세어 stub 을 데이터표로 오인한다
       (메가스터디 20190401004405: wrapper 직접 1행 vs `.//TR` 3,573행).

    2) **콤마 금액**을 요구한다(`\\d{2,}` 금지) — DART 본문은 [표제표, 데이터표] 쌍 구조이고
       표제표에도 '제 4 기 2023.12.31 현재' 같은 **날짜 숫자**가 있어 `\\d{2,}` 로는 데이터표와
       구분되지 않는다. 실측(2015+ 무작위 120건): 이 조건 없이는 본문 표의 **147개가 표제표**인데
       데이터표로 오인돼 '단위 미선언'으로 집계됐다(전체 미선언 160개의 92%).
    """
    # 판정 실체는 `section_detector.table_has_amount_rows` 한 곳에 있다 —
    # 표제 back-scan 경계(statement_titles)와 같은 술어를 써야 어긋나지 않는다.
    return table_has_amount_rows(tbl, minimum)


_R402_SINGLE_CELL_SCE = True   # R402 switch (off = a one-cell newline-joined SCE table is not read, as before)
_R402_AMOUNT_LINE_RE = re.compile(r"^[(（]?-?[\d,]+(?:\.\d+)?[)）]?$")


def _r402_is_value_line(line: str) -> bool:
    """A value cell of a one-cell SCE blob: an amount, a '-' dash, or a full-width blank (U+3000)."""
    t = line.strip(" \t\r")
    if t == "":
        return False
    return t == "-" or _R402_AMOUNT_LINE_RE.match(t) is not None or t.strip("\u3000") == ""


def expand_single_cell_sce_table(tbl):
    """R402 - rebuild a statement of changes in equity that is printed as ONE row with ONE cell whose
    lines are `과 목`, the column names, then `label / value x N` records (Haitai 20141201000889 separate
    SCE). Returns a new TABLE element (TR/TD per record) or None when the cell does not have exactly
    that shape; every line is kept as printed (R0-2), nothing is added or moved."""
    rows = table_direct_rows(tbl)
    if len(rows) != 1:
        return None
    from parser.xml.table_extractor import _get_cells
    cells = _get_cells(rows[0])
    if len(cells) != 1 or cells[0].count("\n") < 20:
        return None
    lines = [ln for ln in cells[0].split("\n") if ln.strip(" \t\r") != ""]
    if not lines or re.sub(r"\s+", "", lines[0]) != "과목":
        return None
    first_val = next((k for k, ln in enumerate(lines) if k and _r402_is_value_line(ln)), None)
    if first_val is None or first_val < 3:
        return None
    ncols = 0
    while first_val + ncols < len(lines) and _r402_is_value_line(lines[first_val + ncols]):
        ncols += 1
    # the column names sit between '과 목' and the first record label (the line before its values)
    if ncols < 2 or first_val - 1 - 1 != ncols:
        return None
    header = lines[:first_val - 1]
    records: list[list[str]] = []
    i = first_val - 1
    while i < len(lines):
        label = lines[i]
        if _r402_is_value_line(label):
            return None                      # a value where a label should be: the shape is not what we think
        j = i + 1
        vals: list[str] = []
        while j < len(lines) and _r402_is_value_line(lines[j]):
            vals.append(lines[j])
            j += 1
        if len(vals) not in (0, ncols):
            return None                      # a record with a short/long value run: do not guess
        records.append([label] + vals)
        i = j
    if not any(len(r) == 1 + ncols for r in records):
        return None
    out = etree.Element("TABLE")
    body = etree.SubElement(out, "TBODY")
    for row in [header] + records:
        tr = etree.SubElement(body, "TR")
        for cell in row:
            etree.SubElement(tr, "TD").text = cell
    return out


# 손익계산서 내용 시그니처: 매출/영업수익 행 + 영업이익/당기순이익 행. BS(잔액)·SCE(자본변동)·
# CF(현금흐름)·주석 어디에도 이 **조합**은 없다 → 무제목 IS·주석문장 오제목('재무상태표' 언급으로
# BS 오분류) 을 내용으로 확정/교정한다(지노믹트리 2016 등).
_IS_REV_RE = re.compile(r"매출액|매출총이익|영업수익|보험영업수익|보험서비스수익")
_IS_PROFIT_RE = re.compile(r"영업이익|영업손익|당기순이익|당기순손익")
_BS_TOTAL_RE = re.compile(r"자산총계|부채총계|자본총계|자산\s*총계|부채와자본총계")


def _looks_like_income_statement(tbl) -> bool:
    """표의 **행 라벨**에 매출/영업수익 계정과 영업이익/당기순이익 계정이 함께 있으면 IS."""
    from parser.xml.table_extractor import _get_cells
    has_rev = has_profit = False
    for tr in table_direct_rows(tbl):
        cells = _get_cells(tr)
        label = cells[0] if cells else ""
        if _IS_REV_RE.search(label):
            has_rev = True
        if _IS_PROFIT_RE.search(label):
            has_profit = True
        if has_rev and has_profit:
            return True
    return False


# 이익잉여금처분계산서/결손금처리계산서의 **행 라벨** 시그니처. 4대 재무제표 어디에도
# 이 계정들은 나오지 않는다(BS 의 '미처분이익잉여금' 은 자본 항목 한 줄이라 아래 ②가 가른다).
_APPROP_ROW_RE = re.compile(
    r"미처분이익잉여금|미처리결손금|처분전이익잉여금|처분전결손금"
    r"|이익잉여금처분액|결손금처리액|차기이월")
# 4대 재무제표임을 확정하는 행 라벨(있으면 처분계산서가 아니다).
# ★2026-08-05(R4-2) — "부채자본총계"·"자본과부채총계"(순서가 뒤바뀐 BS 대차합계 표기) 추가.
#   팬엔터테인먼트 20181114002948 BS(재무제표_직접작성 수기입력 서식)는 대차합계를
#   "부채자본총계"로만 쓰고 "자산총계"/"부채총계"/"부채와자본총계" 어느 것도 안 쓴다.
#   같은 표에 자본 세부항목으로 "미처분이익잉여금" 행이 있어(정상 BS 구성) 이 확정 라벨이
#   없으면 처분계산서로 오판돼 진짜 BS 가 통째로 배제됐다(R4-2 로 분류가 성공하기 전엔
#   stmt=None 에서 이미 걸러져 이 가드에 도달하지 못해 드러나지 않던 결함).
_REAL_STMT_ROW_RE = re.compile(
    r"영업활동현금흐름|영업활동으로인한현금흐름|투자활동현금흐름|재무활동현금흐름"
    r"|자산총계|부채총계|부채와자본총계|부채자본총계|자본과부채총계|매출액|영업수익|매출총이익")


def _looks_like_appropriation(tbl) -> bool:
    """표의 **행 라벨**이 이익잉여금처분계산서/결손금처리계산서인가.

    ★ 왜 내용까지 봐야 하는가(2026-08-05 실측, 계양전기 20220420000289):
      처분계산서의 표제가 **현금흐름표 표제와 글자 그대로 동일**한 문서가 있다 —
      제출사가 같은 제목표를 재사용했다. 제목·구조로는 구분이 불가능하고 내용만이 가른다.
      (이름 표지는 `_APPROPRIATION_RE`, 구조는 `title_text_owned` 가 이미 맡는다.)

    판정은 두 조건을 **모두** 요구한다 — 값이 아니라 계정명만 보므로 추측이 아니다:
      ① 처분계산서 고유 계정이 있다(미처분이익잉여금·이익잉여금처분액·차기이월 …)
      ② 4대 재무제표 확정 계정이 **없다**(영업활동현금흐름·자산총계·매출액 …)
    ②가 없으면 '미처분이익잉여금' 한 줄을 가진 정상 BS 를 처분계산서로 오판한다.
    """
    from parser.xml.table_extractor import _get_cells
    has_approp = False
    for tr in table_direct_rows(tbl):
        cells = _get_cells(tr)
        label = re.sub(r"\s+", "", cells[0]) if cells else ""
        if _REAL_STMT_ROW_RE.search(label):
            return False                 # 진짜 재무제표 — 판정 종료
        if _APPROP_ROW_RE.search(label):
            has_approp = True
    return has_approp


def _looks_like_balance_sheet(tbl) -> bool:
    """표의 행 라벨에 자산/부채/자본 총계가 있으면 BS(잔액표)."""
    from parser.xml.table_extractor import _get_cells
    for tr in table_direct_rows(tbl):
        cells = _get_cells(tr)
        if cells and _BS_TOTAL_RE.search(cells[0]):
            return True
    return False


def _balance_sheet_by_compact_totals(tbl) -> bool:
    """R383 guard: the table has a 자산총계 row and a 부채총계/자본총계 row, read with ALL whitespace
    removed (삼성생명 prints '자       산       총       계'; `_looks_like_balance_sheet` misses it)."""
    from parser.xml.table_extractor import _get_cells
    labels = set()
    for tr in table_direct_rows(tbl):
        cells = _get_cells(tr)
        if cells:
            labels.add(re.sub(r"\s+", "", cells[0]))
    return "자산총계" in labels and ("부채총계" in labels or "자본총계" in labels)


_CF_ROW_RE = re.compile(r"영업활동현금흐름|영업활동으로인한현금흐름|투자활동현금흐름|재무활동현금흐름")


def _looks_like_cashflow(tbl) -> bool:
    """표의 행 라벨에 영업/투자/재무활동현금흐름이 있으면 CF."""
    for tr in table_direct_rows(tbl):
        cells = _get_cells(tr)
        label = re.sub(r"\s+", "", cells[0]) if cells else ""
        if _CF_ROW_RE.search(label):
            return True
    return False


# ★R127(2026-09-15, 잔여 header-fallback 14건 재조사로 발견) — 자본변동표(SCE) 데이터
# 열이름(자본금/자본잉여금/이익잉여금 등)이 **첫 데이터행**에 3개 이상 동시 등장하면
# SCE 로 본다. THEAD 가 없는 서식은 이 첫 행이 사실상의 헤더 역할을 한다.
# ★R164-b(2026-09-22) — `기타불입자본`·`기타자본구성요소` 추가. 실측 KD
# 20150515001189 별도 SCE 열이름은 '자본금·기타불입자본·기타자본구성요소·
# 미처분이익잉여금(미처리결손금)·자본 합계' 인데, 옛 목록으로는 `자본금` 과
# (미처분)`이익잉여금` **2개만** 걸려 임계값(3) 미달로 SCE 가 아니라고 판정됐다.
# 둘 다 자본변동표에만 쓰이는 자본 구성요소 명칭이라 BS/IS/CF 헤더에는 나타나지 않는다.
# R275 - `보통주납입자본`·`기타자본항목` are equity-component column names too (코스리거글로벌
# 20150813000705 / 20150513003244 SCE: with `주식발행초과금`·`이익잉여금` only 2 matched, so the
# `결손금처리액` row made the whole SCE read as an appropriation statement and it was dropped).
_R275_MORE_SCE_COLUMN_NAMES = True
_SCE_COLUMN_LABELS_BASE = (r"자본금|자본잉여금|이익잉여금|자본조정|기타포괄손익누계액|비지배지분|주식발행초과금"
                           r"|기타불입자본|기타자본구성요소")
_SCE_COLUMN_LABELS_RE = re.compile(_SCE_COLUMN_LABELS_BASE)
_SCE_COLUMN_LABELS_RE_R275 = re.compile(_SCE_COLUMN_LABELS_BASE + r"|보통주납입자본|기타자본항목")
# R406 switch: the bare column name '기타자본' (위지트 20150331000399: 자본금/자본잉여금/기타자본/이익준비금/자본 합계) counts too;
# only 2 names matched, so the SCE got no positive evidence and the appropriation guard dropped the whole table.
# '기타자본구성요소'/'기타자본항목' stay one match each (they come first in the alternation).
_R406_BARE_OTHER_CAPITAL_COLUMN = True
_SCE_COLUMN_LABELS_RE_R406 = re.compile(_SCE_COLUMN_LABELS_BASE + r"|보통주납입자본|기타자본항목|기타자본")


def _looks_like_equity_changes_header(tbl) -> bool:
    """표의 첫 데이터행이 자본변동표(SCE) 특유의 자본항목 열이름 3개 이상을 동시에
    담고 있으면 True.

    실측(한화투자증권 20200515000970 CF_C, 비큐AI 20210323000745 CF_S) — 원문 자체가
    "라. 연결현금흐름표"/"라. 현금흐름표" 캡션을 **엉뚱하게 SCE 데이터 표 바로 앞에**
    붙여놓아(진짜 CF 데이터는 그 뒤 별도 무제목 표에 orphan 으로 남음), 표제만 보는
    분류기가 SCE 데이터를 CF 로 그대로 적재했다 — table_seq=0 에 "2018.1.1(전전기초)"
    같은 자본 롤포워드 행이 CF statement 로 오염된 것을 report_lines 직접 대조로 확인.
    표제가 아니라 **표 자신의 내용**으로 SCE 를 가려낸다(R6 판정불가 방지 정신과 동일).

    ★첫 두 행을 합쳐서 본다 — 비큐AI 20210323000745 CF_S 실측: 열이름이 한 행이
    아니라 두 행에 걸쳐 나뉘어 있다("자본금/기타불입자본/이익잉여금(결손금)/합계"
    1행 + "주식발행초과금/감자차(손)익/자본조정" 2행, THEAD/COLSPAN 없는 순수 TR
    나열이라 한 행만 보면 2개만 걸려 임계값(3) 미달이었다).

    ★R151(2026-09-20) — **공백을 제거하고** 본다. DART 는 열이름에 자간을 벌려 넣는
    서식을 흔히 쓰는데('과 목  자 본 금  자 본잉여금  기타포괄손익누계액  이 익잉여금
    자기주식  총 계'), 원문 그대로 매칭하면 `자본금`·`자본잉여금`·`이익잉여금` 이 전부
    빗나가고 공백 없는 `기타포괄손익누계액` 1개만 걸려 임계값(3) 미달로 False 가 됐다.
    그래서 R148(표지 없는 SCE 물리분할표 이어붙이기)이 발동하지 못해 **당기 롤포워드 표가
    통째로 유실**됐다 — 실측: KB금융 20180814002480(2018H1) 별도 자본변동표(캠페인
    원문전체대조 이슈#18). 같은 함정을 `_is_metadata_only`·
    `classify_statement_in_body_section` 은 이미 공백 제거로 처리하고 있었다 —
    이 술어만 규약에서 빠져 있었다.
    """
    rows = table_direct_rows(tbl)
    if not rows:
        return False
    # ★R164-b(2026-09-22) — 창을 첫 **세** 행으로 넓혔다(종전 두 행).
    #   실측: 삼진엘앤디 20260513000016 · 삼화전자공업 20160330003638 연결 SCE 는
    #   0행이 COLSPAN 배너(`['', '자본']`)고, 1행이 '지배기업의 소유주에게 귀속되는
    #   지분 / 비지배지분 / 자본 합계', **2행**에 자본 구성요소 열이름(자본금·연결자본
    #   잉여금·연결기타포괄손익누계액·연결이익잉여금)이 온다. 두 행만 보면 배너+중간
    #   계층만 읽어 임계값 미달 → SCE 가 아니라고 판정됐다.
    #   3행이면 충분한 근거: 배너(0) + 그룹계층(1) + 구성요소(2) 가 관측된 최대 깊이다.
    #   ★이 술어는 R127·R127b·R148·R164 가 공유하므로 확장 영향을 2015+ 전수로 재서
    #   확인했다(변경 표 귀속 diff, `scripts/measure_r164b_predicate_widening.py`).
    cells: list = []
    for r in rows[:3]:
        cells += _get_cells(r)
    joined = re.sub(r"\s+", "", "".join(cells))
    labels_re = _SCE_COLUMN_LABELS_RE_R275 if _R275_MORE_SCE_COLUMN_NAMES else _SCE_COLUMN_LABELS_RE
    if _R406_BARE_OTHER_CAPITAL_COLUMN and _R275_MORE_SCE_COLUMN_NAMES:
        labels_re = _SCE_COLUMN_LABELS_RE_R406
    return len(labels_re.findall(joined)) >= 3


def _looks_like_income_or_cashflow_face(tbl) -> bool:
    """R194 — 자본 구성요소 열이 **없는** IS/CF 본문 표인가(SCE 표제 아래 붙은 오귀속 판정용).

    R127 의 거울이다: R127 은 IS/CF/BS 표제 아래 SCE 데이터가 붙은 경우를 막았고, 이 술어는
    **SCE 표제 아래 IS/CF 데이터가 붙은 경우**를 막는다. 판정은 표 자신의 행 라벨만 본다
    (매출+이익 계정 / 영업·투자·재무활동현금흐름). BS 술어는 쓰지 않는다 — `_BS_TOTAL_RE`
    가 '자본총계'를 포함해 정상 SCE 도 걸리기 때문이다.
    """
    if _looks_like_equity_changes_header(tbl):
        return False
    return _looks_like_income_statement(tbl) or _looks_like_cashflow(tbl)


def _build_synthetic_table(rows: list) -> etree._Element:
    """TR 목록을 독립된 `<TABLE><TBODY>...</TBODY></TABLE>` 로 깊은 복사해 담는다.

    원본 트리는 건드리지 않는다 — 원본 TR 을 그대로 reparent 하면 원본 문서에서 그 행들이
    사라져(lxml 은 자식을 붙이면 기존 부모에서 떼어낸다) 같은 파싱 패스 안의 이후 주석
    전사 등에 영향을 준다. `deepcopy` 로 독립 복제본을 만들어 원본은 그대로 둔다.
    """
    tbl = etree.Element("TABLE")
    tbody = etree.SubElement(tbl, "TBODY")
    for tr in rows:
        tbody.append(copy.deepcopy(tr))
    return tbl


def _split_headed_multi_statement_table(tbl) -> list[tuple[str, "etree._Element"]] | None:
    """표 하나에 재무제표 여러 개가 물리적으로 이어붙어 있을 때(헤더행 재등장으로 경계
    표시) 구간별로 분리해 `[(stmt_code, synthetic_table), ...]` 로 반환한다.

    실측 이노시뮬레이션 20190405000147·20200330004128(2026-08-07) — `2.연결재무제표`/
    `4.재무제표` 섹션 안 물리적 TABLE 이 **딱 1개**인데, BS 데이터(자산총계~부채와자본총계)가
    끝나자마자 같은 TABLE 안에서 헤더행("과 목"+기간)이 **다시** 나타나며 IS 데이터가
    이어붙어 있다. 기존 R4-2 폴백 2종 어느 것도 이 패턴을 못 잡는다:
      · `owned_merged_title` — 표가 여러 개일 때 표 자신 첫 행이 재무제표명이어야 하는데,
        여긴 표가 1개뿐이고 첫 행이 제목이 아니라 헤더다.
      · `titleless_bs_start` — 헤더 다음 첫 계정명이 정확히 "자산" 이어야 하는데, 이 표는
        중간 총계 행 없이 "Ⅰ.유동자산" 으로 바로 시작해 조건에 안 걸린다.

    ★★ 호출측 필수 조건 — `titleless_bs_start` 와 동일하게, 그 표가 섹션의 **첫 번째
    금액표일 때만**(위치) 호출할 것.

    구간 판별은 각 구간의 **내용**(행 라벨)만 본다 — `_looks_like_balance_sheet`
    (자산총계/부채총계/부채와자본총계) → `_looks_like_income_statement`(매출+영업이익) →
    `_looks_like_cashflow`(영업/투자/재무활동현금흐름) 순으로 시도한다. 구간이 2개 미만
    (헤더 재등장 없음)이거나, 어느 구간이든 판별 실패·같은 statement 중복이면 **전체
    None**(R6: 확정 못 하면 추측하지 않는다 — 부분 성공을 허용하지 않는다. 자본변동표는
    이 패턴에서 실측된 바 없어 다루지 않는다 — 나오면 판별 실패로 자연히 보류된다).

    단위는 이 표 안에 없다(R4-1 doc_default 로 확보 — `titleless_bs_start` 와 동일 근거).
    """
    trs = table_direct_rows(tbl)
    if not trs:
        return None

    segments: list[list] = []
    cur: list = []
    for tr in trs:
        cells = _get_cells(tr)
        first = re.sub(r"\s+", "", cells[0]) if cells else ""
        if _HEADER_LABEL_RE.match(first):
            if cur:
                segments.append(cur)
            cur = [tr]
        elif cur:
            cur.append(tr)
    if cur:
        segments.append(cur)
    if len(segments) < 2:
        return None  # 헤더 재등장 없음 — 이 함수의 대상이 아니다

    results: list[tuple[str, "etree._Element"]] = []
    seen: set[str] = set()
    for seg_rows in segments:
        synth = _build_synthetic_table(seg_rows)
        if _looks_like_balance_sheet(synth):
            stmt = "BS"
        elif _looks_like_income_statement(synth):
            stmt = "IS"
        elif _looks_like_cashflow(synth):
            stmt = "CF"
        else:
            stmt = None
        if stmt is None or stmt in seen:
            return None  # 구간 판별 실패 또는 중복 — 전체 보류
        seen.add(stmt)
        results.append((stmt, synth))
    return results


# 원문에서 "이 칸은 진짜로 비었다"고 볼 수 있는 표기 — report_lines.py::
# _LABEL_REGION_PLACEHOLDERS 와 같은 집합(2026-09-06, R73 후속 트랙①). `_emit_section`의
# 선두-None 절삭 가드가 "raw_amounts[i]가 이 집합에 속하는지"로 진짜 공백과 `parse_amount()`
# 값-거부(숫자 텍스트인데 결과가 None)를 가른다 — 아래 `_emit_section` 본문 참고.
_TEXT_BLANK_AMOUNT_PLACEHOLDERS = frozenset(["", "-", "‐", "―", "–", "—", "ㅡ"])


def _emit_section(
    section_code: str,
    tables_with_unit: list[tuple],
    *,
    add,
    mapper,
    corp_code: str,
    rcept_no: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
) -> None:
    """한 섹션(BS_C 등)의 데이터 TABLE 들을 컬럼기반으로 읽어 fact 방출.

    tables_with_unit = [(table_elem, unit, section_kind), ...].
    interim(H1/Q1/Q3) IS·CF 2단 누적컬럼 처리 포함.
    """
    basis, period_kind = _SECTION_META[section_code]
    fs_section = section_code.split("_")[0].lower()
    tables = [t for t, _, _ in tables_with_unit]
    unit_of = {id(t): u for t, u, _ in tables_with_unit}
    kind_of = {id(t): k for t, _, k in tables_with_unit}
    # 반기/1·3분기 flow(IS·CF) 표는 [3개월|누적] 2단 헤더에서 누적컬럼만 채택(연도 정합).
    # Q1 은 3개월=누적이라 [당기3개월,당기누적,전기3개월,전기누적] 4열에서 위치기반 num_cols=3
    # 절삭 시 당기값이 전기 슬롯에 중복되고 전기값이 전전기로 오라벨되는 버그가 있었음(DEF-4).
    interim_flow = fs_section in ("is", "cf") and report_fiscal_period in ("H1", "Q1", "Q3")
    cum_maps = {id(t): (_interim_cumulative_cols(t) if interim_flow else None) for t in tables}
    # 금융업 interim IS·CF 는 [당기3개월|당기누적|전기3개월|전기누적] 2단 표와 별도 [전기|전전기]
    # 연간비교 표가 공존한다. 연간비교 표를 위치순 처리하면 전년 FY값이 당기 컬럼으로 오염된다.
    # ⟹ 2단 표가 하나라도 있으면 2단 표만 처리(연간비교 표 스킵; 그 FY값은 연간보고서서 취득).
    has_2tier = interim_flow and any(v is not None for v in cum_maps.values())
    data_tables = sorted(tables, key=lambda t: len(t.findall(".//TR")), reverse=True)

    for table in data_tables:
        cum_map = cum_maps[id(table)]
        if has_2tier and cum_map is None:
            continue  # 2단 표 존재 시 연간비교(비2단) 표는 스킵
        unit = unit_of[id(table)]
        # ★ 단위 미선언 표는 **추측하지 않고 통째로 건너뛴다**(추측 금지 원칙).
        # 과거엔 앞 형제 5개를 뒤져 단위를 주워오거나(_detect_unit_near_table) 없으면 원(1)으로
        # 가정했다. 그 추측이 3S(원문 (단위:백만원) 오기)·네오크레마(천원 오기) 같은 원문 결함과
        # 겹치면 ×10³~10⁶ 오염이 그대로 적재된다. 미선언은 **보류큐** 대상이지 추측 대상이 아니다.
        if unit is None:
            logger.debug(f"[extract2/text] 단위 미선언 → 스킵(보류): {rcept_no} {section_code}")
            continue
        # 누적컬럼이 4번째 등 뒤쪽일 수 있으므로 금액셀을 넉넉히 확보
        n_cols = max(cum_map) + 1 if cum_map else 3
        # ★ 귀속 섹션 컨텍스트(보험/금융 손익계산서): '당기순이익의 귀속' 다음의 지배/비지배는
        # 당기순이익 귀속(controlling/noncontrolling_ni 정답), '총포괄이익(손익)의 귀속' 다음은
        # 총포괄손익 귀속 → 같은 라벨('지배기업의소유주')이 max-abs 로 controlling_ni 를 총포괄값
        # (예 한화손해보험 267B vs 정답 손익귀속 61.26B)으로 오염. 총포괄 귀속 헤더 이후는 제외.
        comp_attr = False
        # direct_only=True: 깨진 XML(</TABLE> 누락)에서 wrapper 가 문서 전체를 품는 경우
        # `.//TR` 은 주석·후속 섹션 행까지 재무제표로 읽는다(DB손해보험 51행 → 5,218행).
        # preserve_col_positions — report_lines.py::_emit_section_lines() 와 동일 근거
        # (Gate B 버그①, 2026-08-24). cum_map 표만 6-column 압축을 끈다.
        for row in extract_rows(table, multiplier=unit, num_cols=n_cols, direct_only=True,
                                 preserve_col_positions=(cum_map is not None)):
            if not row.account_name:
                continue
            nm = row.account_name
            if "귀속" in nm:
                # '총포괄손익의 귀속' 뿐 아니라 '포괄손익의 귀속'(총 없이)도 총포괄 귀속 헤더다.
                # 분기 결합표는 [총포괄손익 총계 → 당기순이익의 귀속(지배/비지배) → 포괄손익의 귀속
                # (지배/비지배)] 순이라, 당기순이익 귀속 헤더가 total_comprehensive 통과 플래그를
                # 되돌린 뒤 '포괄손익의 귀속' 헤더로 다시 총포괄 귀속임을 표시해야 지배분 소유주지분
                # 총포괄값(삼성물산 2023Q3 지배 50,712억 vs 정답 손익귀속분)이 오염되지 않는다.
                if "총포괄" in nm or "포괄손익" in nm:
                    comp_attr = True
                elif "순이익" in nm or "순손익" in nm:
                    comp_attr = False
            mapping = mapper.map(row.account_name, fs_section=fs_section)
            if comp_attr and mapping.account_code in ("is.controlling_ni", "is.noncontrolling_ni"):
                continue  # 총포괄손익 귀속 라인 — 당기순이익 귀속(controlling/noncontrolling) 오염 방지
            # ★ '총포괄...귀속' 헤더가 없는 보고서 대응: 'X.총포괄손익' 총계 라인을 통과하면 이후의
            # 지배/비지배 귀속은 (당기순이익 귀속이 아니라) 총포괄손익 귀속이다. 번호형 소항목
            # ('1.지배기업소유주지분')만 나열해 '귀속' 키워드가 없는 케이스(현대해상 등, 손익귀속
            # 5,746억 vs 총포괄귀속 -6,479억 오염)를 잡는다. 총포괄손익 총계 자체는 이 라인에서
            # is.total_comprehensive_income 로 매핑돼 스킵 대상이 아니므로 emit 후 플래그만 켠다.
            if mapping.account_code == "is.total_comprehensive_income":
                comp_attr = True
            if cum_map is not None:
                pairs = [(off, row.amounts[pos]) for pos, off in cum_map.items()
                         if pos < len(row.amounts) and row.amounts[pos] is not None]
                if not pairs:
                    # ★ 축약(누적-only) 요약행: 상세행은 [3개월,누적,3개월,누적] 4셀이나 총계/귀속
                    # 요약행(당기순이익·지배/비지배 귀속)은 누적값 2개만 가져 누적컬럼(1,3) 위치가 비고
                    # 값이 0·2 등에 실린다 → 누적컬럼이 전부 비면 존재 값을 순서대로 col0,col1.. 로 채택.
                    # (상세행은 누적셀 존재 → 폴백 미발동. interim net_income/controlling 소실 해결.)
                    # ★2026-09-06(R74 후속, 트랙①) — report_lines.py::_emit_section_lines 의
                    # 동형 분기와 함께 고친다. 이 폴백은 "cum_map 목표 칸이 진짜 비었다"는
                    # 전제인데, `raw_amounts`가 숫자 텍스트인데 `amounts`만 None이면(=
                    # `_AMOUNT_SANE_MAX` 값-거부) 그 전제가 깨진다(실측 00378363 3S FY2023
                    # Q3 — 자기모순 단위로 당기·전기 누적값이 둘 다 거부되자, 이 폴백이 전기
                    # **3개월**값을 당기누적으로 둔갑시켰다). 거부의 증거가 있으면 이 폴백을
                    # 쓰지 않고 결측으로 남긴다.
                    raws = row.raw_amounts
                    targets_rejected = any(
                        pos < len(raws) and raws[pos].strip() not in _TEXT_BLANK_AMOUNT_PLACEHOLDERS
                        for pos in cum_map)
                    if not targets_rejected:
                        present = [a for a in row.amounts if a is not None]
                        pairs = list(enumerate(present))
            else:
                # ★ 선두 None(주석/빈 컬럼) 제거 후 열거: 보고서 금액 컬럼은 항상 당기(col0)부터
                # 시작하므로, 표 파서가 끼워넣은 phantom 선두 빈칸은 col_index 를 한 칸씩 밀어
                # 당기 값을 전기 연도로 오귀속한다(보험 손익계산서 'VIII.당기순이익' [None,48.25B,…]
                # → col1=전년 오귀속 → net_income 소실 → net_income_fill 이 총포괄 지배귀속 채택).
                # 내부 None 은 보존(컬럼 의미 유지), 선두 None 만 절삭해 첫 실값=당기(col0).
                # ★2026-08-29(§5.4, classB 유형1): 위 phantom-column 동기는 R19(2026-08-24
                # `_split_label_amounts` 주석컬럼 처리)가 이미 원천에서 해소한다 — 여기 남는
                # 선두 None은 원문이 실제로 그 기간을 미공시한 경우가 있다(trade_payables
                # 6개사 12행 원문대조 + corpus census로 확증, ~22,000행 규모, CF 위주).
                # `acontext_missing[i]=True`(TE+ACODE 있고 ACONTEXT 없음 — DART 원문이 명시한
                # "이 기간 미공시")인 칸 앞에서는 절삭을 멈춰 그 칸을 진짜 결측(None)으로 남긴다.
                # 신호가 없는 칸(TD 등)은 기존 동작 그대로 절삭 — R19 사각지대 안전망 유지,
                # 회귀 불가능. 근거: docs/plans/gateb_trade_payables_classB_stale_column_
                # investigation_2026-08-29.md §5~6.
                # ★2026-09-06(R73 후속, 트랙①) — report_lines.py::_emit_section_lines 의
                # 동형 분기와 함께 고친다(위 쌍둥이 로직 원칙). `raw_amounts[i]`가 진짜
                # 숫자 텍스트인데 `amounts[i]`가 None이면 원문이 비운 게 아니라
                # `parse_amount()`의 `_AMOUNT_SANE_MAX`(R3, 1경원 상한) 가드가 값을 거부한
                # 것이다(단위선언 자기모순 필링에서 발생 — 실측 00204226 소프트센 FY2022).
                # 이 칸에서도 절삭을 멈춰 결측으로 남긴다. 근거:
                # docs/plans/report_lines_sanemax_reject_compaction_shift_design_2026-09-06.md
                amts = row.amounts
                flags = row.acontext_missing
                raws = row.raw_amounts
                lead = 0
                while (lead < len(amts) and amts[lead] is None
                       and not (lead < len(flags) and flags[lead])
                       and (lead >= len(raws) or raws[lead].strip() in _TEXT_BLANK_AMOUNT_PLACEHOLDERS)):
                    lead += 1
                pairs = list(enumerate(amts[lead:]))
            for col_idx, amount in pairs:
                if amount is None:
                    continue
                add(_row_to_fact(
                    row=row, col_idx=col_idx, amount=amount,
                    basis=basis, period_kind=period_kind, mapping=mapping,
                    corp_code=corp_code, rcept_no=rcept_no,
                    report_fiscal_year=report_fiscal_year,
                    report_fiscal_period=report_fiscal_period,
                    fiscal_period=report_fiscal_period, unit=unit,
                    fs_type=section_code, section_kind=kind_of[id(table)],
                ))


def extract_facts(
    file_path: str | Path,
    *,
    rcept_no: str,
    corp_code: str,
    report_fiscal_year: int,
    report_fiscal_period: str,
) -> list[ExtractedFact]:
    """
    Track B(텍스트) 추출. **표제기반 본문표 식별이 1차**, 놓친 핵심 섹션만 레거시 detect_sections
    폴백, 그래도 핵심 섹션 전무면 요약재무정보 폴백.
    같은 (acode, 합성 context) 셀 중복 시 1개로 합치되 금액 보유 행 우선.
    """
    root = _parse_xml_file(Path(file_path))
    if root is None:
        logger.warning(f"[extract2/text] XML 루트 없음: {file_path}")
        return []

    fin_type = _detect_fin_type(root, file_path=file_path)
    mapper = get_mapper()
    dedup: dict[tuple[str, str], ExtractedFact] = {}

    conflicts: set[tuple[str, str]] = set()

    def _add(fact: ExtractedFact):
        """같은 (acode, acontext) 셀 중복 처리.

        ★ 2026-07-17: **max-abs 채택 폐지**(추측 금지 원칙).
        구버전은 충돌 시 '더 큰 |금액|이 단위완전=정답'이라며 큰 쪽을 채택했다. 근거는 단일
        사례(엘브이엠씨 USD/KRW 표)였는데, 그 가정을 **모든 충돌에 일반화**해 사실상 단위 추측을
        dedup 으로 위장한 것이었다(패자는 흔적 없이 소멸). 실제로 원문 단위 오기(3S ×10⁶,
        네오크레마 ×10³)가 실재하므로 '큰 쪽=정답'은 성립하지 않는다.
        ⟹ **금액이 다른 충돌이 나면 둘 다 버리고 보류**한다(결측 > 오염).
        금액이 같은 중복은 무해하므로 1개만 유지한다.
        """
        key = (fact.acode, fact.acontext_raw)
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = fact
            return
        if prev.amount_won is None:
            dedup[key] = fact
            return
        if fact.amount_won is None or fact.amount_won == prev.amount_won:
            return                      # 동일값 중복 → 무해, 기존 유지
        conflicts.add(key)              # 값이 다른 충돌 → 판정 불가 → 보류

    # ── DART 섹션 기반 본문표 식별 (유일 경로) ────────────────────────────
    groups = _detect_body_statement_tables(root, fin_type)

    # ★ 폴백 2종 폐지(2026-07-17). 되살리지 말 것 — 둘 다 실제 오염원이었다:
    #
    #  · F4 레거시 갭필(detect_sections + find_section_tables): 표제 앵커가 없어 **주석표를
    #    집었다**. DB손해보험 20230927000457 은 구 표제정규식이 6섹션을 전부 거부해 이 폴백으로
    #    떨어졌고, 폴백이 빈 표제의 주석표(백만원 단위)를 BS_S 로 채택 → 별도 이익잉여금
    #    **8.5경원**(정답 8.56조 × 10⁶)이 std_v2 에 적재돼 DQ=1(정상)로 앱에 노출됐다.
    #    (DQ 는 항등식을 보는데 양변이 균일하게 ×10⁶ 되면 항등식이 성립해 못 잡는다.)
    #
    #  · F5 요약재무정보 폴백(_extract_summary): 요약표를 **본문과 동일한 fs_type/source_ref**
    #    (`BS_C/자산총계`)로 적재해 사후 구분이 불가능했다. 요약은 본문이 아니다.
    #
    # 이제 섹션이 없거나(구형 서식) 본문 섹션에서 표를 못 찾으면 **빈 결과**를 반환한다.
    # 호출측이 보류로 처리한다 — 추측으로 채우지 않는다(결측 > 오염).
    for code, tables_with_unit in groups.items():
        _emit_section(
            code, tables_with_unit, add=_add, mapper=mapper,
            corp_code=corp_code, rcept_no=rcept_no,
            report_fiscal_year=report_fiscal_year,
            report_fiscal_period=report_fiscal_period,
        )

    # 값이 엇갈린 충돌 셀은 판정 불가 → 적재하지 않는다(보류큐 대상).
    for key in conflicts:
        dedup.pop(key, None)
    if conflicts:
        logger.debug(f"[extract2/text] 값 충돌로 보류한 셀 {len(conflicts)}개: {rcept_no}")

    if not groups:
        logger.debug(f"[extract2/text] 본문 섹션 없음 → 빈 결과(보류): {rcept_no} "
                     f"fy{report_fiscal_year} {report_fiscal_period}")

    return list(dedup.values())
