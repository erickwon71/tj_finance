"""
Gate B — 보고서 face 표 독립 재추출 + DB(std_v2) 100% 일치 감사.

이 모듈의 핵심 원칙(PRD 04):
  - **표준화 파이프라인과 독립**: reconcile(source 선택)·standardize(규칙) 를 거치지 않고
    원본 보고서의 face 표를 직접 다시 읽는다 → 같은 버그를 양쪽이 공유하지 않음.
  - **보고서 표시단위 정확 일치**: round(DB_amount_won × 10^ADECIMAL) == 보고서 표시값.
    Track A(XBRL) 는 ADECIMAL 권위라 won-공간에서 동치 비교가 정확하다. 단, 무차원(홈/합계)
    fact 가 문서에 **유일하게** 등장하고, 그와 어긋나는 ADECIMAL 을 가진 차원분해 fact 들을
    각자의 ADECIMAL 로 합산한 값이 **실제로 그 합계와 산술적으로 일치할 때만**(항등식,
    §8-A `_adecimal_signals` 참고) 그 ADECIMAL 로 override 한다 — "권위"는 파일 전체가
    아니라 **검증된 합산 항등식**이 이긴다("형제 태그가 서로 일치"만으로는 부족했다 — 회귀
    이력은 `_adecimal_signals` docstring 참고).
  - 감사 대상은 std_v2 의 **최종 소비값**(시각화에 쓰는 표준 계정). 이 값이 그 statement 의
    source 보고서 face 표에 **실제로 그 계정 부류로 등장**하는지 검증한다.

iteration 1 = Track A(xbrl_acode) 백엔드. Track B(xml_text) 백엔드는 후속.

숫자 파싱은 추출기(parse_amount)를 재사용하지 않고 본 모듈 자체의 리터럴 파서를 쓴다
(독립성 — 추출기의 숫자/단위 버그를 감사가 공유하지 않도록).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from parser.xml.dart_xml_parser import _parse_xml_file
from fin2.extract.acontext import parse_acontext
from fin2.taxonomy.concept_map import map_acode

_XBRL_PREFIXES = ("ifrs-full_", "dart_")

# std_v2 표준 필드 → canonical 계정 (앵커/고신뢰 셋 우선).
# basis(statement_type) 와 무관하게 계정 부류 일치만 본다.
STD_FIELD_CANONICAL: dict[str, str] = {
    # ── BS ──
    "total_assets": "bs.total_assets",
    "current_assets": "bs.current_assets",
    "cash": "bs.cash",
    "inventory": "bs.inventory",
    "ppe": "bs.ppe",
    "total_liabilities": "bs.total_liabilities",
    "current_liabilities": "bs.current_liabilities",
    "total_equity": "bs.total_equity",
    "controlling_equity": "bs.controlling_equity",
    "retained_earnings": "bs.retained_earnings",
    "trade_payables": "bs.trade_payables",
    # ── IS ──
    "revenue": "is.revenue",
    "cogs": "is.cogs",
    "gross_profit": "is.gross_profit",
    "operating_income": "is.operating_income",
    "ebt": "is.ebt",
    "tax_expense": "is.tax_expense",
    "net_income": "is.net_income",
    "controlling_ni": "is.controlling_ni",
    # ── CF ──
    "cfo": "cf.operating",
    "cfi": "cf.investing",
    "cff": "cf.financing",
    "capex": "cf.capex",
    "dividends_paid": "cf.dividends_paid",
}

# 앵커(가장 중요·라벨↔계정 모호성 없음) — 감사를 먼저 신뢰가능하게 채우는 부분집합.
ANCHOR_FIELDS = (
    "total_assets", "total_liabilities", "total_equity",
    "revenue", "operating_income", "net_income",
    "cfo", "cfi", "cff",
)

# DIRECT = 단일 보고서 face 라인에 1:1 대응(strict 100% 일치 대상).
# 제외:
#  - 합성 필드(capex=cf.capex+cf.capex_intangible 등) → 단일 라인 아님, 자기일관성으로 별도 검증.
#  - controlling_*(지배지분) → 별도(separate) 재무제표엔 지배/비지배 구분 없어 face 라인 부재
#    (std 는 net_income/total_equity 동일값으로 채움) → CONSOLIDATED 에서만 face 라인 존재.
DIRECT_FIELDS = tuple(
    f for f in STD_FIELD_CANONICAL if f not in ("capex",)
)
# 연결에서만 face 라인이 존재하는 지배지분 필드.
_CONSOLIDATED_ONLY = ("controlling_equity", "controlling_ni")

# canonical 접두어 → statement(BS/IS/CF)
def _statement_of(canonical: str | None) -> str | None:
    if not canonical:
        return None
    if canonical.startswith("bs."):
        return "BS"
    if canonical.startswith("is."):
        return "IS"
    if canonical.startswith("cf."):
        return "CF"
    return None


@dataclass
class FaceLine:
    """보고서 face 표의 한 라인(독립 재추출 산출). col_index=0(당기)만 수집."""
    statement: str | None      # BS/IS/CF (canonical 기준; 미매핑은 period_kind 추정)
    basis: str | None          # consolidated/separate/None
    acode: str
    canonical: str | None
    label: str
    displayed_value: int       # 보고서 표시값(단위 미환산, 리터럴)
    adecimal: int | None       # 표시단위(원 환산용)
    is_cumulative: bool = False  # 반기/3분기 누적(YTD) 셀 — std_v2 IS/CF 가 저장하는 값
    is_instant: bool = False     # ACONTEXT 가 시점(instant) 컨텍스트 — BS 잔액. Q1/H1/Q3 BS 셀은 누적 표지(A)가 붙어
    # is_cumulative=True 로 읽히지만 report_lines BS 행은 False 라 Phase B 키에서 이 값으로 정규화한다.
    from_gapfill: bool = False   # 표제기반 실패→detect_sections 갭필로 찾은 표(휴리스틱, 저신뢰)
    row_label: str | None = None  # 같은 <TR>의 라벨 셀 원문 텍스트(_row_label_text) — Gate B
    # Phase B(계층2 GC §4-3) report_lines.label_raw 매칭용. 기존 `label`(값 셀 텍스트,
    # Phase A audit_std_row/evidence 가 사용)과는 용도가 다르므로 별도 필드로 분리 —
    # `label` 의미를 바꾸면 Phase A 회귀가 된다.
    in_body_section: bool | None = None  # DART 챕터 섹션(`2.연결재무제표`/`4.재무제표`) 소속
    # 표 안의 셀인가 — `_detect_body_statement_tables`(read_report_face_text 와 공유하는
    # 표 위치 판정, `fin2/extract/text.py`)로 계산. Track A(`read_report_face_xbrl`)는
    # ACONTEXT 의 basis 차원만으로 "본문"을 판정해 온 탓에, basis 태그만 있고 다른 축이
    # 없는 주석표(재고자산 세부분류·사용권자산 롤포워드 등)까지 본문으로 오인해 왔다
    # (Phase B 이식 게이트 1 실측, 2026-09-01, matching rate BS 83.95%/NONE 80.03% vs
    # IS 99.85%/CF 100%). ★기존 필터링을 대체하지 않는 **가산 메타데이터**다 — Phase A
    # (`audit_std_row`/`audit_fields`)는 이 필드를 보지 않으므로 무영향, `_track_a_face()`
    # (Phase B 전용)만 추가로 이 값을 본다. None=판정 시도 안 함(구성자가 안 채운 합성
    # 라인 등, 이때는 배제하지 않음 — 결측>오탐, [[feedback-verify-against-source]]).

    @property
    def amount_won(self) -> int | None:
        """표시값 → 원. amount_won = 표시값 × 10^(-adecimal)."""
        if self.adecimal is None:
            return self.displayed_value
        if self.adecimal < 0:
            return self.displayed_value * (10 ** (-self.adecimal))
        return self.displayed_value  # adecimal>=0: 표시값이 이미 원(반올림 자리)


_NUM_RE = re.compile(r"[0-9][0-9,  ]*\.?[0-9]*")
_NEG_MARK = ("△", "▲", "▵", "−", "-", "(")
# R174 — a first current-period cell that reads 'nothing happened'.
_DASH_CELLS = frozenset({"-", "−", "–", "―", "－", "—"})
_NOTE_ONLY_RE = re.compile(r"^[\d,\s.]{1,12}$")


_PAREN_MINUS_NEGATIVE = True
_NOTE_SPLIT_CELLS = True
_SPLIT_NUMBER_JOIN = True
_GROUPED_FULL_RE = re.compile(r"[(△▲−-]?[0-9]{1,3}(?:,[0-9]{3})*\)?")
_SPLIT_GROUP_JOIN = True
_SPLIT_GROUP_RE = re.compile(r"(?<=[0-9]),\s+(?=[0-9]{3}(?![0-9]))")
_DASH_OTHER_CURRENT_CELLS = True
_TRAIL_DECOR_STRIP = True
_TRAIL_DECOR_TAIL_RE = re.compile(r"(?<=[0-9)])[=＝_─—―━\s]+$")
_GROUPED_AMOUNT_FIRST = True
_GROUPED_FIRST_RE = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?=\s+[0-9])")


def _is_multi_note_ref(cell: str) -> bool:
    from parser.xml.table_extractor import _NOTE_REF_PATTERN, _AMOUNT_GROUPED_PATTERN, _TRAIL_DECOR_RE
    ns = _TRAIL_DECOR_RE.sub('', re.sub(r"\s+", "", cell or ""))
    return bool(',' in ns and _NOTE_REF_PATTERN.match(ns) and not _AMOUNT_GROUPED_PATTERN.match(ns))
_PAREN_MINUS_RE = re.compile(r"^\(\s*[-−]\s*\)\s*[0-9]")


def parse_displayed(text: str) -> int | None:
    """
    보고서 셀 텍스트 → 표시 정수값(리터럴, 단위 미환산). 추출기와 독립한 자체 파서.
    음수: 괄호 (1,234) / △ / − / 선행 '-'. 소수는 반올림. 비수치/공란 None.
    """
    if not text:
        return None
    t = text.strip().replace(" ", " ")
    if not t:
        return None
    if _SPLIT_NUMBER_JOIN and "\n" in t:
        # '6\n,601,658,41\n6': a number broken at arbitrary points is one number when joining it gives a valid grouped amount
        joined = re.sub(r"\s+", "", t)
        if _GROUPED_FULL_RE.fullmatch(joined):
            t = joined
    if _SPLIT_GROUP_JOIN:
        # '4,244,\n863': a thousands group broken over two lines is one number
        t = _SPLIT_GROUP_RE.sub(",", t)
    if _TRAIL_DECOR_STRIP:
        # '(3,939,166,174)==============': the extractor drops the underline decoration, so does the audit
        t = _TRAIL_DECOR_TAIL_RE.sub("", t)
    neg = t.startswith("(") and t.rstrip().endswith(")")
    if not neg and t[:1] in ("△", "▲", "▵", "−", "-"):
        neg = True
    # '(-)N' is the double-marked minus that the loader reads as negative (appendix T21)
    if not neg and _PAREN_MINUS_NEGATIVE and _PAREN_MINUS_RE.match(t):
        neg = True
    m = _NUM_RE.search(t)
    if not m:
        return None
    if _GROUPED_AMOUNT_FIRST:
        # '1,661,694,495 8,766,105 (20,856)': several amounts compacted into one cell, the first one is the cell
        g = _GROUPED_FIRST_RE.match(m.group(0))
        if g:
            m = g
    digits = m.group(0).replace(",", "").replace(" ", "")
    if not digits or digits == ".":
        return None
    try:
        val = float(digits)
    except (ValueError, OverflowError):
        return None
    import math
    if not math.isfinite(val):   # 비정상 셀(자릿수 과다 → inf) 방어
        return None
    iv = int(round(val))
    return -iv if neg else iv


def _cell_text(te) -> str:
    raw = (te.text or "").strip()
    if not raw:
        p = te.find("P")
        if p is not None:
            raw = (p.text or "").strip()
    if not raw:
        raw = "".join(te.itertext()).strip()
    return raw


# ADECIMAL="INF" marks a value of infinite precision: the cell prints the exact value (per-share amounts in won,
# share counts, ratios), nothing is scaled. It used to read as "no ADECIMAL" and fell back to the document default
# unit, so the EPS '3,870' of 한국가스공사 20260814001753 became 3,870,000,000 (x1e6, 백만원) against the DB's 3,870.
_INF_ADECIMAL_EXACT = True


def _parse_adecimal(te) -> int | None:
    raw = te.get("ADECIMAL", "")
    if _INF_ADECIMAL_EXACT and isinstance(raw, str) and raw.strip().upper() == "INF":
        return 0
    try:
        return int(raw)
    except (ValueError, TypeError):
        return None


def _amount_won(displayed: int, adecimal: int | None) -> int:
    if adecimal is not None and adecimal < 0:
        return displayed * (10 ** (-adecimal))
    return displayed


def _adecimal_signals(root) -> tuple[dict[tuple, int], set[tuple]]:
    """(acode, basis, col_index, is_cumulative) 키 단위로 두 신호를 한 번의 순회로 모은다:

      1. verified_adecimal — 차원분해(멤버) fact 들이 **같은 축(axis) 아래 실제로 그 무차원
         합계에 더해져서 일치하는지(항등식)** 검증된 ADECIMAL 만 담는다.
      2. ambiguous_home — 무차원(홈) fact 가 **같은 키로 2개 이상, 서로 다른 값으로** 등장한
         키의 집합(override 를 아예 하지 말아야 할 키 — 아래 참고).

    ★2026-08-12(§8-A, docs/plans/std_v3_native_gate_b_plan_2026-08-11.md Phase3-부록) —
    노루페인트(00583442) 등 실측(trade_payables·inventory)으로 확정된 DART 렌더러 결함:
    같은 acode 의 **무차원(홈/합계) fact** 가 ADECIMAL=0(원 단위)으로 잘못 태깅되는 반면,
    바로 옆 **차원분해**(카테고리 등 멤버) fact 들은 정확한 배율(예: -3=천원)을 갖는다 —
    표시 리터럴은 둘 다 같고 배율 태그만 다르다.

    ★★2026-08-12 회귀 #1+수정 — "형제가 ADECIMAL 에 만장일치"만으로 신뢰했던 최초 구현은
    00583442 cash 를 111,779,270,286원(정답)에서 ×1000 으로 **망가뜨렸다**. 원인: 같은
    acode+context 가 문서 안에서 본문 재무상태표 표(전체정밀도)와 주석표(천원 반올림, 오태깅)
    에 각각 **무차원**으로 중복 등장 — dedup 은 정답(본문표)을 골랐는데 형제 맵은 acode 만
    보고 주석표 쪽 형제를 끌어와 덮어썼다. → 무차원 fact 가 같은 키로 서로 다른 값으로
    2번 이상 나오면(ambiguous_home) override 후보에서 제외.

    ★★★2026-08-12 회귀 #2+재수정 — ambiguous_home 가드를 더해도 00146861 cash 등에서
    **또** 망가졌다: 이번엔 무차원 fact 는 유일(문서에 1번뿐)했지만, "차원분해 형제"라고
    믿은 fact 들이 사실은 이 합계의 **구성요소가 아니라** 전혀 무관한 다른 주석(예: 공정가치
    서열 주석이 우연히 같은 acode+ACONTEXT 접두를 재사용)이었다 — "형제 ADECIMAL 만장일치"
    는 그 fact 들이 진짜 합계-구성요소 관계인지는 전혀 증명하지 못한다. **그래서 신뢰
    기준을 "태그 일치"에서 "산술 항등식"으로 바꾼다**: 같은 축(axis) 이름 조합을 공유하는
    차원분해 fact 들을 모아 **각자 자신의 ADECIMAL 로 원화 환산해 합산**했을 때, 그 합이
    무차원 합계를 **어떤 후보 ADECIMAL 로 환산한 값과 실제로 일치**할 때만 그 ADECIMAL 을
    신뢰한다(허용오차: 그 자리수 1단위, 발행사 반올림 관용). 구성요소가 2개 미만이면(=진짜
    분해가 아니라 단일 재태깅일 수 있음) 증거 부족으로 보류. 같은 (축조합,멤버조합) 이
    서로 다른 값으로 중복 등장하면(=00146861 cash 처럼 무관한 fact 재사용 신호) 그 멤버는
    폐기한다 — 짐작 금지, [[feedback-verify-against-source]].
    """
    dims_by_key: dict[tuple, dict[tuple, set]] = {}
    home_groups: dict[tuple, set[tuple]] = {}
    for te in root.findall(".//TE[@ACODE]"):
        acode = te.get("ACODE", "")
        if not acode.startswith(_XBRL_PREFIXES) or len(acode) > 255:
            continue
        ctx = parse_acontext(te.get("ACONTEXT", ""))
        if not ctx.parsed:
            continue
        key = (acode, ctx.basis, ctx.col_index, ctx.is_cumulative)
        displayed = parse_displayed(_cell_text(te))
        if displayed is None:
            continue
        if ctx.is_dimensional:
            edims = tuple(ctx.extra_dims)
            dims_by_key.setdefault(key, {}).setdefault(edims, set()).add(
                (displayed, _parse_adecimal(te)))
        else:
            home_groups.setdefault(key, set()).add((displayed, _parse_adecimal(te)))

    ambiguous_home = {k for k, v in home_groups.items() if len(v) > 1}

    verified_adecimal: dict[tuple, int] = {}
    for key, home_vals in home_groups.items():
        if key in ambiguous_home:
            continue
        (home_disp, home_ade), = home_vals
        by_axis_sig: dict[tuple, list[tuple[int, int | None]]] = {}
        for edims, vals in dims_by_key.get(key, {}).items():
            if len(vals) != 1:
                continue   # 같은 멤버조합이 서로 다른 값으로 중복 등장 → 이 멤버 자체가 불신
            axis_sig = tuple(a for a, _m in edims)
            by_axis_sig.setdefault(axis_sig, []).append(next(iter(vals)))
        for member_vals in by_axis_sig.values():
            if len(member_vals) < 2:
                continue   # 구성요소 2개 미만 = 합산 항등식으로 검증할 증거 부족
            adecimals = {a for _d, a in member_vals}
            if any(a is None for a in adecimals):
                continue
            total_won = sum(_amount_won(d, a) for d, a in member_vals)
            for cand in adecimals:
                if cand == home_ade:
                    continue
                cand_won = _amount_won(home_disp, cand)
                tol = max(1, 10 ** max(0, -cand))
                if abs(cand_won - total_won) <= tol:
                    verified_adecimal[key] = cand
                    break
            if key in verified_adecimal:
                break
    return verified_adecimal, ambiguous_home


_NI_TOTAL_RE = re.compile(
    r"^당?(기|분기|반기)(?:\([^)]{1,6}\))?의?순(이익|손익|손실)|"
    r"^순(?:이익|손익|손실)의\s*귀속"
)
# R47-b(2026-08-26, docs/PARSING_RULES.md) — 앵커 라벨 앞에 붙는 번호/구분 접두사를 벗겨낸
# 뒤에 위 _NI_TOTAL_RE 를 적용한다. 원문 표본(70건 중 24건, 하이록코리아·서희건설 등) 실측:
# 로마숫자("XⅢ." — ASCII 'X'+유니코드 'Ⅲ' 혼용 표기 포함)·괄호번호("(1)")·"연결"/"별도" 등
# 개체 접두사가 `^`-앵커를 깨서 정답 섹션이 아예 안 열렸다. `^`-앵커 자체는 유지
# (법인세비용차감전순이익 같은 상위 소계가 앵커를 잘못 여는 걸 막는 안전장치, 위 구조함수
# docstring §1 참고) — 접두사만 벗기지, 패턴을 느슨하게 풀지 않는다.
# ★R47-c 조사 중 추가 발견(2026-08-26) — 두 갈래 더 넓힘:
#   (a) 기간어와 순 사이에 괄호 별칭이 끼는 표기("당기(분기)순이익(손실)의 귀속", 심텍홀딩스
#       00152127 실측) — 위 `(?:\([^)]{1,6}\))?`.
#   (b) 기간어 자체가 아예 없이 "순이익의 귀속"만 쓰는 표기(삼영 00127255 실측: TOTAL 행은
#       "당기순이익(순손실)"로 정상 매치하지만, 그 뒤 실제 귀속 섹션 헤더는 별도로 다시
#       "순이익의 귀속"만 나옴 — 첫 매치 뒤 OCI 행들을 거쳐 "총포괄" CLOSE 로 섹션이 닫히고,
#       진짜 귀속 헤더는 그 뒤에 나와 원래 정규식으론 재오픈이 안 됐다). "의 귀속" 접미를
#       필수로 요구해 좁게 열어(법인세비용차감전순이익 등 상위 소계와 혼동 안 되도록) 안전.
_ANCHOR_NUMBERING_RE = re.compile(r"^[IVXLCMⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫⅬⅭⅮⅯ]{1,6}[.)]\s*")
_ANCHOR_PAREN_NUM_RE = re.compile(r"^\(\d{1,2}\)\s*")
_ANCHOR_ENTITY_PREFIX_RE = re.compile(r"^(?:연결|별도|당사|회사)\s*")


def _is_ni_total_anchor(label: str) -> bool:
    """`_NI_TOTAL_RE`를 접두사 제거 후 적용 — R47-b, 위 주석 참고."""
    stripped = label
    for _ in range(3):  # 번호+개체접두 이중부착 대비(예: "Ⅹ.연결당기순이익")
        new = _ANCHOR_NUMBERING_RE.sub("", stripped, count=1)
        new = _ANCHOR_PAREN_NUM_RE.sub("", new, count=1)
        new = _ANCHOR_ENTITY_PREFIX_RE.sub("", new, count=1)
        if new == stripped:
            break
        stripped = new
    return bool(_NI_TOTAL_RE.search(stripped))


_MAX_SECTION_SPAN = 20   # rows scanned after an anchor before giving up (real spans: 2-11)
# ★2026-08-22 (P1C 잔여회귀 조사 중 발견, 네오위즈 00628860 등): 총포괄손익 TOTAL 행 마커.
# 순이익 TOTAL 앵커(위 _NI_TOTAL_RE, "포괄" 없음 요건으로 앵커 자체가 총포괄행이 되는 것은
# 이미 막고 있었으나, 앵커 이후 아직 '지배'/'비지배' 쌍을 못 찾은 채 span 을 소진하기 전에
# **총포괄손익 TOTAL 행을 먼저 지나치면**(예: 당기순손익→기타포괄손익 항목들→총포괄손익→
# 지배기업 소유주지분/비지배지분(=총포괄 귀속, 오답)→...→당기순손익 재등장→지배주주지분손익/
# 비지배지분손익(=진짜 순이익 귀속, 정답)) 상태기계가 그 구분을 못 하고 총포괄 귀속 쌍을
# 순이익 귀속으로 오채택한다 — "기타포괄손익"(OCI 구성요소, 총포괄과 무관하게 흔함)은
# 포함하지 않고 총계 라인만 잡도록 '총포괄' 리터럴로 좁힌다("기타포괄"엔 '총'이 없어 안전).
_TOTAL_COMPREHENSIVE_RE = re.compile(r"총포괄")


def _ni_attribution_structural_candidates(root) -> list[FaceLine]:
    """Structural candidate widening for is.controlling_ni/is.noncontrolling_ni — mirrors
    fin2/layer3/combine.py::_ni_attribution_structural_candidates() (R24, 2026-08-15,
    docs/plans/std_v3_controlling_ni_mismap_structural_fix_design_2026-08-15.md), independently
    reimplemented here against raw XML (this module is deliberately independent of the
    standardization pipeline — see module docstring — so the logic is duplicated, not imported).

    Root cause (docs/plans/gate_b_facereader_controlling_ni_fix_design_2026-08-15.md §1-B):
    some filers tag the NI-attribution ('...의 귀속') section's owner/NCI rows with a
    company-specific extended ACODE (`entity{corp}_...`), which `_XBRL_PREFIXES` never
    admits, while the standard `ifrs-full_`/`dart_` ACODE for the same concept is mistagged
    into the comprehensive-income attribution section instead (or a SCE/EPS row). The
    correct candidate never enters is.controlling_ni's/is.noncontrolling_ni's pool at all.

    This does NOT pick a value — it only widens the candidate pool (monotonic — can only
    turn an existing fail into a pass, never break an existing pass, since `audit_fields()`
    PASS is "db_won found anywhere in the candidate set", not "single best value chosen").

    It reads document structure (TR sequence), not label text on its own (which is what's
    unreliable here). ★2026-08-15, verified against four distinct real layouts in the
    original 24-row population (코아시아씨엠·이노메트리·코렌텍·유니온) that a looser
    anchor rule (earlier cuts of this function, matching any '순이익'|'손익' substring
    anywhere) misfires on in two different ways:
      1. Some filers print an explicit no-value header row ('분기순이익(손실)의귀속') before
         the owner/NCI breakdown; others print **no header row at all** — the breakdown
         follows directly after the net-income **total** row itself ('분기순이익(손실)' /
         '반기순손익' / '당분기순손익', which carries a real value/ACODE). `_NI_TOTAL_RE`
         requires the label to **start with** (optional 당) + 기/분기/반기 immediately
         followed by 순이익/순손익 — loose enough to cover the several spellings filers use
         for the same "net income (loss) for the period" concept (당기/분기/반기/당분기 ×
         순이익/순손익, 코렌텍 한 회사 안에서만도 분기별로 표현이 갈림), tight enough to
         exclude an upstream subtotal like
         '법인세비용차감전순이익(손실)' (profit *before* tax — no breakdown ever follows
         it) from wrongly opening a section (코아시아씨엠 FY 회귀, 2026-08-15 발견 — a
         looser match opened *there* instead of at the real total two rows later, so the
         real owner/NCI breakdown fell outside the section entirely). That matched row
         (header or total, value or not) is the **anchor**; never itself a candidate member.
      2. The **member** rows themselves can have their own sub-breakdown rows nested under
         them (코렌텍: '지배기업의 소유주지분' is followed by '계속영업분기순손익'/
         '중단영업분기순손익' — continuing/discontinued-operations detail of that same
         owner line — before '비지배지분' finally appears). Those sub-lines also contain
         '손익' (though not the anchor prefix) and lack '지배', so if anchor-detection ran
         again mid-section it could still misfire on some other layout and discard the
         '지배' member already collected. So **anchor detection only runs when not already
         inside a section** — once inside, only '지배' membership is checked; anything else
         is silently skipped (not a section-closer), and a bounded row span
         (`_MAX_SECTION_SPAN`, generous over the ~2-11 rows real sections span) is the sole
         safety valve against runaway scans.
      Within a section, membership is closed **as soon as** it has collected exactly one
      '비지배'-labeled row and one without (checked after every append — "closest match
      wins", which also naturally avoids picking up unrelated same-shaped tables much
      further down the document). That '비지배' row is an is.noncontrolling_ni candidate
      and the other is an is.controlling_ni candidate — regardless of what its own label
      literally says. Any span that ends without exactly one of each (via the safety valve)
      is silently discarded — no guessing (결측>오염, [[feedback-verify-against-source]]).

    SCE(자본변동표) 배제가 따로 필요 없는 이유: SCE expresses 지배/비지배 via **column**
    (TH) headers, not a TE row label containing '지배' (코렌텍 실측 확인, 설계문서 §2-B) —
    `tr.findall("TE")` returns empty for a TH-only row, so the state machine never even
    sees it.

    col_index 0(당기)만 수집 — read_report_face_xbrl()의 기본 스코프와 일치."""
    extra: list[FaceLine] = []
    in_section = False
    members: list[tuple[str, list]] = []  # [(label, [value_TE, ...]), ...] in current section
    span = 0   # rows scanned since the anchor — safety valve, see docstring

    def _flush() -> None:
        nci = [m for m in members if "비지배" in m[0]]
        cni = [m for m in members if "비지배" not in m[0]]
        if len(nci) != 1 or len(cni) != 1:
            return   # ambiguous section shape -> skip, don't guess
        for label, tes, canon in (
            (cni[0][0], cni[0][1], "is.controlling_ni"),
            (nci[0][0], nci[0][1], "is.noncontrolling_ni"),
        ):
            for te in tes:
                acode = te.get("ACODE", "")
                if not acode or len(acode) > 255:
                    continue
                ctx = parse_acontext(te.get("ACONTEXT", ""))
                if not ctx.parsed or ctx.is_dimensional or ctx.col_index != 0:
                    continue
                displayed = parse_displayed(_cell_text(te))
                if displayed is None:
                    continue
                extra.append(FaceLine(
                    statement="IS", basis=ctx.basis, acode=acode, canonical=canon,
                    label=label[:80], displayed_value=displayed, adecimal=_parse_adecimal(te),
                    is_cumulative=ctx.is_cumulative,
                    row_label=label,
                ))

    for tr in root.findall(".//TR"):
        tes = tr.findall("TE")
        if not tes:
            continue
        label = _cell_text(tes[0])
        value_tes = [te for te in tes[1:] if te.get("ACODE") and te.get("ACONTEXT")]

        if not in_section:
            if _is_ni_total_anchor(label) and "포괄" not in label and "지배" not in label:
                in_section = True
                members = []
                span = 0
            continue

        # ★2026-08-22: 아직 '지배'/'비지배' 쌍을 못 찾았는데(현재 섹션에 있는 채로) 총포괄손익
        # TOTAL 행을 먼저 지나치면, 그 뒤에 오는 지배/비지배 쌍은 총포괄 귀속이지 순이익 귀속이
        # 아니다 — 이 앵커는 틀렸으니 지금까지 모은 멤버를 버리고(flush 하지 않음) 새 앵커를
        # 찾는다. flush 로 이미 완결된 섹션은 in_section 이 곧장 False 로 꺼지므로 여기 도달할
        # 때는 항상 "아직 못 찾은 채" 상태다.
        if _TOTAL_COMPREHENSIVE_RE.search(label):
            in_section = False
            members = []
            continue

        span += 1
        if "지배" in label:
            # Append even with value_tes=[] — a NCI/owner row can be labeled but untagged
            # (e.g. NCI is genuinely 0/not XBRL-tagged for this filer); the section SHAPE
            # check (exactly 1 of each label) must still see it as occupying its slot, or
            # a real-valued sibling gets discarded for no reason. _flush() below simply
            # yields 0 FaceLines for an empty tes list — harmless.
            members.append((label, value_tes))
            nci_n = sum(1 for m in members if "비지배" in m[0])
            if nci_n >= 1 and len(members) - nci_n >= 1:
                _flush()
                in_section = False
                members = []
                continue
        if span >= _MAX_SECTION_SPAN:
            _flush()
            in_section = False
            members = []
    if in_section:
        _flush()
    return extra


def _ni_attribution_text_candidates(root) -> list[FaceLine]:
    """Text-table counterpart of `_ni_attribution_structural_candidates()` above — R35
    (2026-08-20, P3-1 '원인 A' 후속 조사).

    Root cause: some filers render the whole NI-attribution ('...의 귀속') table with
    **no inline-XBRL tagging at all** — not just this row, the entire table is plain
    `<TD>`/`<P>` (실측 2026-08-20, 케이씨씨/엘에스일렉트릭 원문 XML: `<TE ACODE=...>`
    태그 자체가 0개). The TE-based function above requires `tr.findall("TE")` per row
    and silently skips these documents entirely — the correct value is genuinely in
    the report (원문 대조 확인) but never enters the candidate pool → LABEL_UNMATCHED
    (Gate B pending). 실측(2026-08-20 census, `scripts/investigate_p3_cause_a_*`):
    56개사/527건, 전부 pass→pending 이었던 std_v3 값 자체는 원문과 일치(감사기 커버리지
    공백이지 std_v3 버그가 아님).

    ★ 왜 `account_mapper`(범용 라벨 매퍼)로 안 고쳤나: 실제로 흔한 축약형 라벨은
    '지배주주지분'(6자)인데, 이건 '비지배주주지분'(is.noncontrolling_ni)의 **부분문자열**
    이라 그 퍼지 포함매칭이 비지배를 controlling 으로 오귀속한다(실측 유사도 0.977) —
    `account_maps/bs_accounts.py:296` 이 2026-07-18 에 이미 같은 함정을 겪고 이 alias 를
    **의도적으로 빼뒀다**(BS 쪽 controlling_equity). 라벨 텍스트만으로는 이 짧은 형태를
    안전하게 구분할 수 없다는 뜻 — 그래서 여기서도 라벨 매퍼를 쓰지 않는다.

    대신 위 TE 자매함수와 **완전히 같은 앵커/섹션 상태기계**를 쓴다: 개별 라벨의 사전 의미가
    아니라 섹션 안에서 '비지배'가 있는 형제와 없는 형제, 정확히 하나씩이라는 **구조적 위치**만
    본다 — 그 판별은 문서 전체가 아니라 이 섹션 안에서만 상대적이라 '지배주주지분' 짧은 형태를
    만나도 안전하다(같은 섹션의 '비지배주주지분' 형제와 대조되므로).

    안전장치 두 가지:
    1. **스코프 제한** — `_detect_body_statement_tables()`(Track B 텍스트리더·R4-2/R11 과 동일
       근거 공유 컴포넌트)가 반환하는 IS 본문표에만 스캔을 국한한다. TE 판은 ACONTEXT 존재
       자체가 "진짜 XBRL fact"라는 신호라 문서 전체를 훑어도 안전했지만, 태그 없는 TD 는 그런
       신호가 없어 스캔을 안 좁히면 주석의 유사표(예: 종속기업별 순이익 내역)를 오매칭할 위험이
       있다 — 그래서 본문 표로만 제한한다.
    2. **from_gapfill=True** — 매칭 실패는 GAPFILL_UNVERIFIED(pending)로만 남고 FAIL 로
       승격되지 않는다(R24/`_supplement_with_text` 와 동일한 단조성 계약, fail=0 보존).

    호출측(`_with_ni_attribution_text_fallback()`, Track A/B 확정 **이후** 지점 — 그 함수의
    docstring 참고)이 이 개념을 **아무 트랙에서도** 못 찾았을 때만 이 함수를 부른다 — 태그가
    있거나 Track B 제네릭 매퍼가 이미 잡는 절대다수 문서에서 `_detect_body_statement_
    tables()`(비교적 비싼 섹션판정) 재파싱 비용을 안 문다.

    ★ R36(2026-08-20, P3-1 '원인 A' 그룹② 후속) — 열(컬럼) 선택 버그 수정: TD 는 ACONTEXT 가
    없어 `_ni_attribution_structural_candidates()`(TE 판, `ctx.col_index != 0` 로 당기만
    선택)와 달리 어느 컬럼이 당기인지 구조적으로 알 수 없다. 이전 구현은 이 구분 없이 지배/
    비지배 행의 **모든 값 컬럼**(당기·전기·전전기, H1/Q3 는 [당기3개월,당기누적,전기3개월,
    전기누적] 4열)을 전부 후보로 냈다 — 51건/13개사 원문대조 결과(2026-08-20) **전건이
    std_v3 정상값**이었는데도 fail 로 오탐된 원인이 바로 이것: 같은 행의 전기/전전기(또는
    당기3개월, H1/Q3 는 누적이 아니라 3개월 단독이라 당기 누적값과도 다름) 컬럼값이 엉뚱하게
    같은 canonical 의 "값불일치 증거"로 잡혔다(성도이엔지·카카오게임즈 실측, 원문 그대로).
    FY 표는 [당기,전기,전전기] 순 첫 컬럼이 당기이지만, H1/Q3(interim) 표는 [3개월|누적] 2단
    헤더가 있어 첫 컬럼(당기3개월)이 아니라 '누적' 토큰이 붙은 컬럼이 당기 누적값이다(실측:
    성도이엔지 2023H1 지배주주지분 행 [1,451,210,911(당기3개월) / **1,296,834,534(당기누적,
    std_v3 일치)** / 2,501,296,907(전기3개월) / 8,399,952,262(전기누적)]).
    `fin2.extract.text._interim_cumulative_cols()`(Track B 추출기가 같은 문제를 헤더의
    '누적' 토큰 위치로 이미 해결해둔 구조 판정 함수, 값 파싱이 아니라 **표 레이아웃 판정**이라
    이 파일이 이미 공유 중인 `_detect_body_statement_tables()`류와 같은 성격 — 독립성 원칙은
    "숫자를 어떻게 읽는가"에 적용되지, "어느 표가 본문인가/어느 열이 당기인가"라는 구조판정에는
    이미 적용되지 않는다, 위 import 참고)를 재사용해 표 헤더에 [3개월|누적] 2단 구조가 있으면
    '누적' 토큰이 붙은 첫 컬럼(period_offset=0)만, 없으면(FY 또는 헤더 미검출) 첫 값 컬럼만
    채택한다 — 결과적으로 라벨당 값 1개(TE 판의 col_index=0 채택과 동형)만 후보로 낸다.

    ★ 2026-08-24(주석컬럼 보정, `gateb_bugA_col_misselect_optionA_rootfix_plan_2026-08-24.md`
    §3-4 참고) — 이 함수는 `value_tds = tds[1:]`(라벨만 뗀 **원문 물리 셀**, `report_lines.py`
    처럼 `_split_label_amounts()`를 거치지 않는다)에 `cum_map`을 그대로 인덱싱해왔다. 라벨과
    값 컬럼 사이에 '주석' 컬럼이 구조적으로 있는 표(코리안리 20211115001569 원문대조로 확정)
    에서는 물리 인덱스가 cum_map 이 기대하는 상대위치와 한 칸 어긋나 "당기누적" 대신
    "당기3개월"을 채택하는 오정렬이 있었다. 이 함수는 `_split_label_amounts()`의 R19 주석판정
    (`_table_has_comma_note_column`)을 재사용해 **표당 상수** offset을 구한다 — report_lines.py
    쪽(§3-4-2)과 달리 이 함수는 raw TD를 그대로 읽어(_split_label_amounts 의 행별 비대칭 소비를
    거치지 않음) 표 전체에서 물리 칸 수가 균일하므로 표당 상수 offset이 여기서는 안전하다
    (report_lines.py에서 표당 상수가 틀렸던 이유는 그쪽 소비 경로가 이미 부분적으로 주석칸을
    떼어내는 `_split_label_amounts()`를 거쳐 행마다 폭이 달라졌기 때문 — 이 함수는 그 경로를
    안 타므로 해당 안 됨).

    ★ R47(2026-08-26, `docs/plans/faceaudit_ni_attribution_skipgate_design_2026-08-26.md` §2-B) —
    "TE 있으면 skip" 전제가 너무 넓었다. 일부 필러는 NI귀속 행을 `<TE>` 태그로 렌더링하면서도
    ACODE 를 전혀 안 붙인다(원문 대조 확인: 값이 원문에 정확히 있는데 이 함수가 무조건
    건너뛰어 놓친다) — TE 자매함수(`_ni_attribution_structural_candidates`)는 ACODE 있는
    셀만 후보로 내므로, ACODE 없는 TE 행은 **양쪽 함수 모두에서 침묵**한다. 70건 원문 표본
    전수 분류(2026-08-26) 결과 이 패턴이 22건(31%) — 나머지 69%는 앵커 정규식 불일치(34%,
    별도 트랙)·`_detect_body_statement_tables()` 스코프 미스(27%, 별도 트랙)·ACONTEXT 없는
    XBRL 방언(6%, 별도 트랙)으로 이 함수와 무관. 스킵 조건을 "**ACODE 있는** TE가 있으면
    skip"으로 좁히고(행 안의 TE 셀 22건 전수 실측 결과 라벨/값 셀 혼재 없이 균일하게
    ACODE 전무 — 부분적으로만 ACODE 없는 행은 0건, 안전), 셀 추출도 `tr.findall("TD") or
    tr.findall("TE")`로 넓혀 TD 가 없는 행도 처리한다. `_get_cells`/`_table_has_comma_note_column`
    (parser/xml/table_extractor.py)은 TD/TH/TE/TU 를 이미 동일 취급하므로 note_col_offset
    계산은 그대로 안전.

    ★ R47-d(2026-08-26, R47-a/c 검증 중 발견) — 위 스킵 조건을 "ACODE 있으면 skip"으로만
    두면 또 다른 사각지대가 생긴다: 일부 필러(01137383 카카오게임즈, 00761059 등)는 컨텍스트/
    차원/소수점/단위 정보를 별도 `ACONTEXT` 속성이 아니라 **ACODE 문자열 자체에 파이프로
    이어붙인다**(`{concept}|{context_or_empty}|{decimals}|{unit}|`, 문서 전체 `TE[@ACODE]`
    전수 확인 결과 별도 ACONTEXT 속성 0개 — R47-d 방언). `parse_acontext()`
    (`fin2/extract/acontext.py`)는 이 형식을 못 읽으므로, ACODE 만 보고 "TE 자매함수가
    처리했다"고 skip해버리면 자매함수도 결국 못 찾아 **양쪽 다 침묵**(TE_ACODE_NO_ACONTEXT
    8건 실측). 스킵 조건을 자매함수(`_ni_attribution_structural_candidates`)의 실제 채택
    기준과 정확히 동형으로 맞춘다 — ACODE·**ACONTEXT 가 둘 다** 있는 TE 만 "이미 처리됨"으로
    간주. ACONTEXT 가 없으면(방언이든 진짜 미태깅이든) 이 함수가 물리적 컬럼 위치 기반으로
    직접 값을 읽는다(TD 와 동일 취급 — 원래 이 방언의 컨텍스트 정보도 파이프 안에 있긴
    하지만, 그걸 파싱해 XBRL 경로를 태우기보단 이미 검증된 물리 컬럼 폴백을 재사용하는 쪽이
    안전, R47-a와 동일 논리).
    """
    from fin2.extract.text import (
        _detect_body_statement_tables, _detect_fin_type, declared_unit,
        _interim_cumulative_cols,
    )
    from parser.xml.table_extractor import _get_cells, _table_has_comma_note_column

    extra: list[FaceLine] = []
    fin_type = _detect_fin_type(root)
    groups = _detect_body_statement_tables(root, fin_type)
    for section_code, tables_with_unit in groups.items():
        if section_code.split("_")[0] != "IS":
            continue
        basis = "consolidated" if section_code.endswith("_C") else "separate"
        for tbl, unit, _kind in tables_with_unit:
            u = unit if unit is not None else declared_unit(tbl)
            if u is None:
                continue
            adecimal = _adecimal_from_unit(u)
            # None ⇒ FY(연간비교, 첫 컬럼=당기) 또는 [3개월|누적] 헤더 미검출.
            # 값 있음 ⇒ H1/Q3 등 interim: {amount_position: period_offset}, offset 0=당기누적.
            cum_map = _interim_cumulative_cols(tbl)
            # 이 표가 라벨-값 사이에 주석 컬럼을 구조적으로 쓰는지(R19 판정 재사용) — 쓰면
            # value_tds(=tds[1:])의 idx 0이 실제로는 주석 칸이라 cum_map 위치가 1칸 밀린다.
            note_col_offset = 1 if _table_has_comma_note_column(
                [_get_cells(tr) for tr in tbl.findall(".//TR")]) else 0
            in_section = False
            members: list[tuple[str, list]] = []
            span = 0

            def _flush() -> None:
                nci = [m for m in members if "비지배" in m[0]]
                cni = [m for m in members if "비지배" not in m[0]]
                if len(nci) != 1 or len(cni) != 1:
                    return
                for label, tds, canon in (
                    (cni[0][0], cni[0][1], "is.controlling_ni"),
                    (nci[0][0], nci[0][1], "is.noncontrolling_ni"),
                ):
                    for idx, td in enumerate(tds):
                        # 당기(누적) 컬럼 하나만 채택 — 위 R36 docstring 참고.
                        # note_col_offset: 주석 컬럼이 있는 표는 idx 0이 주석 칸이므로 뺀다
                        # (2026-08-24, 위 docstring 참고).
                        if cum_map is not None:
                            if cum_map.get(idx - note_col_offset) != 0:
                                continue
                        elif idx != note_col_offset:
                            continue
                        displayed = parse_displayed(_cell_text(td))
                        if displayed is None:
                            continue
                        extra.append(FaceLine(
                            statement="IS", basis=basis, acode="", canonical=canon,
                            label=label[:80], displayed_value=displayed, adecimal=adecimal,
                            is_cumulative=True, from_gapfill=True,
                        ))

            for tr in tbl.findall(".//TR"):
                # R47(2026-08-26): ACODE·ACONTEXT 가 **둘 다** 있는 TE만 "이미 TE 자매함수가
                # 처리"(자매함수의 admission 기준, `value_tes = [... if ACODE and ACONTEXT]`과
                # 정확히 동형) — 아래 R47-d 참고. 한쪽만 있거나 둘 다 없는 TE는 자매함수도
                # 결국 못 잡으므로 skip하지 않고 TD처럼 값을 직접 읽는다(아래 폴백).
                tes = tr.findall("TE")
                if any(te.get("ACODE") and te.get("ACONTEXT") for te in tes):
                    continue   # 중복 방지
                tds = tr.findall("TD") or tes
                if len(tds) < 2:
                    continue
                label = _cell_text(tds[0])
                if not label:
                    continue
                value_tds = tds[1:]
                if not in_section:
                    if _is_ni_total_anchor(label) and "포괄" not in label and "지배" not in label:
                        in_section = True
                        members = []
                        span = 0
                    continue
                # ★2026-08-22 — see the sister TE-based function's identical comment above.
                if _TOTAL_COMPREHENSIVE_RE.search(label):
                    in_section = False
                    members = []
                    continue
                span += 1
                if "지배" in label:
                    members.append((label, value_tds))
                    nci_n = sum(1 for m in members if "비지배" in m[0])
                    if nci_n >= 1 and len(members) - nci_n >= 1:
                        _flush()
                        in_section = False
                        members = []
                        continue
                if span >= _MAX_SECTION_SPAN:
                    _flush()
                    in_section = False
                    members = []
            if in_section:
                _flush()
    return extra


# ★2026-08-28(gateb_faceaudit_inventory_ppe_acode_gap_design_2026-08-28.md) — face_audit.py
# 전용 acode alias 오버레이. concept_map.py::ACODE_TO_CANONICAL(운영 fin2/extract/xbrl.py 의
# store_facts 도 소비 — R23 시점 주석 "감사 전용"은 stale)는 건드리지 않는다. BS face 본문이
# 실제로 쓰는 acode 변형(HD현대일렉트릭·NC·오션인더블유·세미파이브 원문 4/4 확인)인데
# concept_map.py 미등록이라 canonical=None 으로 후보집합에서 탈락 → 유일 후보로 남는 주석
# 합계행(DART 렌더러 ADECIMAL 오태깅, 이미 알려진 함정 클래스)만으로 대조돼 false VALUE_DIFF.
_FACE_AUDIT_EXTRA_ACODE: dict[str, str] = {
    "ifrs-full_InventoriesTotal": "bs.inventory",
    "ifrs-full_PropertyPlantAndEquipmentIncludingRightofuseAssets": "bs.ppe",
    # R328 (2026-11-17): some filers tag the cash flow statement's owners' dividend row with
    # this concept (00138729 '(4)배당금의 지급' -7,683,106,000) and use
    # DividendsPaidClassifiedAsFinancingActivities only in the SCE.
    "ifrs-full_DividendsPaidOrdinaryShares": "cf.dividends_paid",
}

# R328 (2026-11-17): a cash flow canonical is never read from a statement-of-changes-in-equity
# table. The SCE total column is not dimensional, and filers reuse cash flow concepts there
# (DividendsPaidClassifiedAsFinancingActivities = the dividend declared, owners + minority),
# which the reader took as the cash paid: 00138729 2025FY SCE -10,685,985,250 vs CF
# -10,685,473,600; 00194947 2025Q3 SCE total includes the minority dividend.
_R328_CF_NOT_FROM_SCE = True
_SCE_AXIS_TOKEN = "ComponentsOfEquityAxis"


def _in_sce_table(te, cache: dict[int, bool]) -> bool:
    """True when the <TABLE> holding `te` has a cell on the components-of-equity axis."""
    table = next(te.iterancestors("TABLE"), None)
    if table is None:
        return False
    key = id(table)
    if key not in cache:
        cache[key] = any(_SCE_AXIS_TOKEN in (c.get("ACONTEXT") or "")
                         for c in table.iter("TE"))
    return cache[key]


# ★2026-08-28(gateb_trade_payables_classA_udf_acode_label_fallback_design_2026-08-28.md)
# — trade_payables 클래스A(24건, [[gateb-trade-payables-45-triage-2026-08-28]]). 회사고유
# 확장(UDF) acode(entity{corp8}_udf_BS_{timestamp}_... 류)는 태그명 자체에 의미가 없다
# (KX 00657987 원문에서 같은 접미사 패턴이 기타의투자자산·매각예정자산·장기차입금 등
# 전혀 다른 계정에도 재사용됨을 확인) — 위 _FACE_AUDIT_EXTRA_ACODE 같은 정적 사전으로는
# 등록 불가. 대신 같은 <TR> 행의 라벨 셀(형제 TE, ACODE 없음) 텍스트로만 정체를 확인한다.
# 10개사 원문 확인 결과 라벨은 공백(일반/전각) 제거 시 정확히 3종으로 수렴 — 폐집합
# exact-match(부분일치는 "장기매입채무" 같은 무관 계정 오염 위험이 있어 배제).
_ENTITY_EXT_ACODE_RE = re.compile(r"^entity\d{8}_")
_TRADE_PAYABLES_ROW_LABELS: frozenset[str] = frozenset({
    "매입채무",
    "매입채무및기타채무",
    "유동매입채무",
    # B-1-d (2026-11-21): HLB바이오스텝 01189438 2026Q1 — 회사 확장 acode
    # entity01189438_AccountsPayableAndContractLiabilitiesOfCurrentLiabilities.
    "매입채무및계약부채",
})


def _normalize_ws(s: str) -> str:
    return re.sub(r"\s", "", s)


def _row_label_text(te) -> str | None:
    """te 와 같은 <TR> 의 첫 번째 셀(라벨 셀, ACODE 없음) 텍스트. face 표는 항상
    라벨 셀이 행의 첫 <TE> — 레이아웃이 다르면(첫 셀도 ACODE 있음) None 반환(안전)."""
    parent = te.getparent()
    if parent is None:
        return None
    children = list(parent)
    if not children or children[0].get("ACODE"):
        return None
    return _cell_text(children[0])


def _map_acode_face(acode: str) -> str | None:
    """map_acode() 폴백 — face_audit 전용 alias 만 추가(운영 concept_map.py 미변경)."""
    return map_acode(acode) or _FACE_AUDIT_EXTRA_ACODE.get(acode)


def read_report_face_xbrl(file_path: str | Path, all_cols: bool = False,
                          root=None, cf_from_sce: bool = False) -> list[FaceLine]:
    """
    Track A(XBRL) 보고서의 face 라인을 독립 재추출. 기본 col_index=0(당기)·비차원만.

    root: 이미 파싱된 트리를 주입하면 재파싱하지 않는다(성능, ③ Fix 2 —
    docs/plans/gateb_audit_performance_design_2026-08-17.md B2). 이 함수와
    read_report_face_text() 가 같은 파일을 각자 파싱해 필링당 1.90회 파싱하고 있었고,
    파싱 비용의 76%가 sanitize_dart_xml 이라 재파싱이 특히 비쌌다. 트리는 읽기 전용으로만
    쓰이므로(양쪽 모두 변형 없음) 공유가 안전하다. 미주입 시 기존과 동일하게 자체 파싱.

    all_cols=True: col_index 0/1/2(당기·전기·전전기) 모두 포함 — 비교컬럼 폴백 행 검증용
    (그 행 값은 후속 보고서의 전기/전전기 컬럼에 있으므로 col0 만으론 대조 불가).
    Track A 가 아니면(=ifrs/dart ACODE+ACONTEXT 셀 없음) 빈 리스트.

    ADECIMAL 은 원칙상 권위(모듈 docstring)지만, **무차원 합계 fact 가 문서에 유일하게(=같은
    값으로만) 등장하고, 그 값과 어긋나는 ADECIMAL 을 가진 차원분해 fact 들이 실제로 그
    합계에 산술적으로 더해져 일치할 때만**(항등식 검증, `_adecimal_signals`) 그 ADECIMAL 로
    override 한다 — 태그가 서로 "일치"하는 것만으론 부족하다(회귀 #2, 함수 docstring 참고).
    무차원 fact 가 같은 키로 **서로 다른 값**으로 여러 번 나오면(본문표/주석표 중복 재사용
    신호, 회귀 #1) 그 키는 애초에 후보에서 제외한다. 그래도 남는 빈 ADECIMAL(진짜 미태깅)만
    문서 전체 기본단위(R4-1, `document_default_unit`)로 최후 보충한다.
    """
    if root is None:
        root = _parse_xml_file(Path(file_path))
    if root is None:
        return []

    verified_adecimal, _ambiguous_home = _adecimal_signals(root)
    _doc_default_cache: list[tuple] = []   # lazy, at most 1 회 계산(못 찾을 파일에서 재스캔 방지)

    def _doc_default() -> tuple:
        if not _doc_default_cache:
            from fin2.extract.text import document_default_unit
            _doc_default_cache.append(document_default_unit(root))
        return _doc_default_cache[0]

    _body_te_ids_cache: list[set[int] | None] = []   # lazy, at most 1 회 계산

    def _body_te_ids() -> set[int] | None:
        """DART 챕터 섹션(2.연결재무제표/4.재무제표) 소속 표들의 TE 원소 id() 집합.
        None = 판정 자체가 실패(섹션 미검출) → 호출측은 배제하지 말 것(결측>오탐)."""
        if not _body_te_ids_cache:
            from fin2.extract.text import _detect_body_statement_tables, _detect_fin_type
            try:
                fin_type = _detect_fin_type(root)
                groups = _detect_body_statement_tables(root, fin_type)
            except Exception:  # noqa: BLE001 — 판정 실패는 배제(False)가 아니라 미상(None)
                groups = {}
            if not groups:
                _body_te_ids_cache.append(None)
            else:
                ids: set[int] = set()
                for tables_with_unit in groups.values():
                    for tbl, _unit, _kind in tables_with_unit:
                        ids.update(id(te) for te in tbl.findall(".//TE[@ACODE]"))
                _body_te_ids_cache.append(ids)
        return _body_te_ids_cache[0]

    dedup: dict[tuple, FaceLine] = {}
    sce_tables: dict[int, bool] = {}
    for te in root.findall(".//TE[@ACODE]"):
        acode = te.get("ACODE", "")
        if len(acode) > 255:
            continue
        udf_trade_payables = False
        if not acode.startswith(_XBRL_PREFIXES):
            # ★2026-08-28(gateb_trade_payables_classA_udf_acode_label_fallback_design_
            # 2026-08-28.md) — entity 확장(UDF) acode 는 태그명 자체에 의미가 없어(KX
            # 00657987 원문에서 같은 접미사가 기타의투자자산·장기차입금 등 무관 계정에도
            # 재사용됨을 확인) _XBRL_PREFIXES 로 걸러낼 수 없다. 같은 행 라벨이 매입채무류
            # 3종(_TRADE_PAYABLES_ROW_LABELS)일 때만 좁게 admit — 그 외 entity acode 는
            # 기존과 동일하게 skip(스코프 확대 없음, Track A/B 선택에 영향 없음).
            if not _ENTITY_EXT_ACODE_RE.match(acode):
                continue
            label = _row_label_text(te)
            if label is None or _normalize_ws(label) not in _TRADE_PAYABLES_ROW_LABELS:
                continue
            udf_trade_payables = True
        acontext = te.get("ACONTEXT", "")
        if not acontext:
            continue
        ctx = parse_acontext(acontext)
        if not ctx.parsed or ctx.is_dimensional:
            continue
        if not all_cols and ctx.col_index != 0:
            continue
        text = _cell_text(te)
        displayed = parse_displayed(text)
        if displayed is None:
            continue
        adecimal = _parse_adecimal(te)
        key = (acode, ctx.basis, ctx.col_index, ctx.is_cumulative)
        verified = verified_adecimal.get(key)   # already excludes ambiguous_home keys
        if verified is not None and verified != adecimal:
            adecimal = verified
        elif adecimal is None:
            unit, _decl = _doc_default()
            if unit is not None:
                adecimal = _adecimal_from_unit(unit)
        canonical = "bs.trade_payables" if udf_trade_payables else _map_acode_face(acode)
        if _R328_CF_NOT_FROM_SCE and not cf_from_sce and canonical and canonical.startswith("cf.") \
                and _in_sce_table(te, sce_tables):
            continue
        if _R328_CF_NOT_FROM_SCE and canonical == "cf.dividends_paid":
            # R328: a dividends tag on a row whose label has no '배당' is a filer mis-tag
            # (00447007 tags '리스부채의 원금상환' with DividendsPaidClassifiedAsFinancingActivities).
            row_label = _row_label_text(te)
            if row_label is not None and "배당" not in row_label:
                continue
        stmt = _statement_of(canonical)
        if stmt is None and ctx.period_kind == "instant":
            stmt = "BS"
        body_ids = _body_te_ids()
        line = FaceLine(
            statement=stmt, basis=ctx.basis, acode=acode, canonical=canonical,
            label=text[:80], displayed_value=displayed, adecimal=adecimal,
            is_cumulative=ctx.is_cumulative, is_instant=ctx.period_kind == "instant",
            row_label=_row_label_text(te),
            in_body_section=None if body_ids is None else (id(te) in body_ids),
        )
        # 반기/3분기는 같은 (acode,basis)에 누적·3개월 셀이 공존 → is_cumulative 도 키에 포함.
        # all_cols 시 col_index 도 키에 포함(전기/전전기 셀 보존).
        key = (acode, ctx.basis, ctx.is_cumulative, ctx.col_index if all_cols else 0)
        if key not in dedup:
            dedup[key] = line
    lines = list(dedup.values())
    lines.extend(_ni_attribution_structural_candidates(root))
    return lines


def _with_ni_attribution_text_fallback(lines: list[FaceLine], root) -> list[FaceLine]:
    """R35(2026-08-20) — `lines`(최종 확정된 Track A 또는 Track B 산출물) 에
    `_ni_attribution_text_candidates()`(섹션 헤더 기반 구조인식, 스코프 제한 텍스트 폴백)를
    **항상** 덧붙인다.

    ★ 왜 `read_report_face_xbrl()` 내부가 아니라 여기(트랙 확정 이후)에 있나 — 최초 구현은
    `read_report_face_xbrl()` 안에서 붙였다가 즉시 회귀를 실측했다: 그 함수의 반환이
    "비었는가"가 `read_report_face_tracked()`에서 Track A 채택 여부의 신호로도 쓰이는데,
    완전 미태깅 문서(주 ACODE 루프 0건)에서 이 폴백만으로 반환이 non-empty 가 되면 원래
    전체가 Track B(`read_report_face_text`, from_gapfill=False, 문서 전체 재추출)로
    떨어져야 할 문서가 "Track A(자기 자신 포함 사실상 텅 빈)+`_supplement_with_text`
    (from_gapfill=True 로 격하)"로 오분류됐다 — 그 결과 원래 실증거(M1_STRONG)로 잡히던
    진짜 값불일치(fail_b, 성도이엔지 등)가 근거강도만 깎여 GAPFILL_UNVERIFIED(pending)나
    심하면 가짜 PASS 로 가려졌다(실측 51건 중 34건, 2026-08-20 즉시 발견·롤백).
    여기서는 트랙이 이미 확정된 뒤라 그 신호를 건드리지 않는다 — 순수 가산.

    ★2026-08-26(R45 후속, 01137383 예외 조사 — `docs/plans/faceaudit_ni_attribution_
    skipgate_design_2026-08-26.md` §2-A) — "이미 `have`에 있으면 스킵"하던 이전 판정을
    제거했다. 일반 라벨매퍼(`account_mapper.map()`, Track A/B 양쪽 다 이 함수 호출 전에
    이미 실행됨)가 총포괄손익 귀속 섹션의 행을 순이익 귀속으로 오매핑하는 경로가
    최소 2가지 확인됐다(트레일링 마침표가 `account_mapper.py`의 bare 라벨 가드
    `endswith("지분")`을 우회하는 변종, "…지분순이익"류 라벨 자체가 애초에 가드에
    안 걸리는 변종 — 설계문서 §1-A) — 오답이 `have`를 먼저 채워버리면 섹션 헤더로
    정답을 정확히 아는 이 구조인식 폴백이 호출 기회 자체를 못 얻었다(247건 원문실행대조
    중 171건/26개사 확인, 회사고유 라벨 관행이라 매우 반복적으로 재발).
    스킵을 없애고 항상 추가해도 안전한 이유: `_ni_attribution_text_candidates()`는
    후보를 "고르지" 않고 "넓히기만" 하며(자체 docstring 참고, 섹션 형태가 모호하면
    침묵), `audit_fields()`의 PASS 판정은 `val in won_vals`(후보 집합 어디든 일치하면
    성립, 1331줄) — 기존에 이미 채택된(옳든 그르든) 후보 옆에 이 함수의 정답 후보가
    추가로 들어가도 기존 PASS 를 못 깨뜨리고, 기존 오탐(VALUE_DIFF)만 PASS 로
    승격시킬 수 있다(단조 개선). 두 canonical 다 이미 채택돼 있던 경우를 건너뛰던
    이전 최적화는 바로 이 스킵 자체가 결함이었으므로 폐기한다.
    """
    return lines + _ni_attribution_text_candidates(root)


_HANGUL_RE = re.compile(r"[가-힣]")

# 텍스트 섹션코드 → (basis, statement)
_TEXT_SECTION_META = {
    "BS_C": ("consolidated", "BS"), "IS_C": ("consolidated", "IS"), "CF_C": ("consolidated", "CF"),
    "BS_S": ("separate", "BS"), "IS_S": ("separate", "IS"), "CF_S": ("separate", "CF"),
}


def _adecimal_from_unit(unit: int) -> int:
    """단위 배수 → ADECIMAL. 1→0, 1000→-3, 1000000→-6."""
    import math
    if unit <= 1:
        return 0
    return -int(round(math.log10(unit)))


# Foreign-currency-only statement tables (두산밥캣 prints a USD set beside the won face) are read in the
# printed currency; before, they were skipped and the DB rows loaded from them (unit_source='fx_declared')
# found no printed value to meet and showed as line_value_diff.
_FX_TEXT_TABLES = True
# R540: '자산총계' printed with a blank current cell leaves only prior amounts as candidates, so the DB value
# (R538: the printed '자본과부채총계') was compared with the prior year. The same table's total row joins the candidates.
_BLANK_TOTAL_ASSETS_USES_LE = True
_LE_TOTAL_RE = re.compile(r"(자본(과|와|및)부채|부채(와|과|및)자본)(총계|합계|총액)")


def _current_cell_blank(assets: list[str], le_total: list[str]) -> bool:
    """True when the liabilities-and-equity row's first printed cell is blank in the total-assets row."""
    first = next((i for i, c in enumerate(le_total) if parse_displayed(c) is not None), None)
    return first is not None and first < len(assets) and not assets[first].strip()


def read_report_face_text(file_path: str | Path, root=None) -> list[FaceLine]:
    """
    Track B(텍스트) 보고서의 **본문 재무제표 face 표** 라인을 독립 재추출.

    root: 이미 파싱된 트리 주입 시 재파싱 생략(③ Fix 2 — read_report_face_xbrl 참고).

    표 위치·basis(연결/별도) 식별 = 추출기(`fin2.extract.text._detect_body_statement_tables`)와
    **공유**(2026-08-07 수정). 예전엔 이 함수가 독자적으로 "전체 TABLE 스캔 +
    `classify_statement_title(title_text(tbl))`"(표제=데이터표의 **직전 형제 1개**만 봄)를 1차로
    쓰고, 실패하면 `section_detector.detect_sections/find_section_tables`(복잡문서에서 주석·조정표를
    오연결하는 것으로 이미 알려진 legacy 함수) 로 폴백했다. 재무제표명(TITLE)과 기간·단위 표가
    **서로 다른 두 형제 노드**로 분리된 서식(예: `<TITLE>재무상태표</TITLE>` 다음에 별도
    "(단위:원)" 표)에서 표제 텍스트에 재무제표명 토큰 자체가 안 잡혀 1차가 통째로 실패 →
    legacy 폴백이 연결 표 값을 별도 basis 로 오귀속(또는 아예 못 찾음)해 Gate B 가 **오탐
    value_diff** 를 냈다(실측 2023-11 제출 3분기보고서 10개사 479건 — DB 값은 원문과 정확히
    일치했고 감사기만 틀렸다).
    `_detect_body_statement_tables` 는 DART 챕터 섹션(`2.연결재무제표`/`4.재무제표`) 을
    basis 의 권위 있는 근거로 삼아(표제 텍스트의 "연결" 유무에 의존하지 않음) 2026-07-17 재설계
    이후 이 문제 부류를 이미 해결했다 — 감사기가 구버전에 머물러 있었을 뿐이다.

    독립성(유지): 표 **위치**는 추출기와 공유하되, 셀은 table_extractor 컬럼로직 비재사용하고
    **행 내 모든 숫자 셀 리터럴** 읽기(any-column). is_cumulative=True 로 interim 필터 통과.
    요약재무정보표·주석표는 제외(본문만, `_detect_body_statement_tables` 가 이미 보장).
    """
    from parser.xml.table_extractor import (
        _get_cells, _table_has_comma_note_column, _table_has_note_header,
    )
    from parser.common.account_mapper import get_mapper
    from fin2.extract.text import declared_unit, _detect_body_statement_tables, _detect_fin_type

    if root is None:
        root = _parse_xml_file(Path(file_path))
    if root is None:
        return []
    mapper = get_mapper()
    lines: list[FaceLine] = []
    seen: set[tuple] = set()

    def _read_table(tbl, basis, stmt, unit, from_gapfill=False):
        fs_section = stmt.lower()
        adecimal = _adecimal_from_unit(unit or 1)
        tbl_trs = list(tbl.findall(".//TR"))
        table_has_note = (_table_has_note_header(tbl_trs)
                          or _table_has_comma_note_column([_get_cells(tr) for tr in tbl_trs]))
        assets_cells: list[str] | None = None
        le_row: tuple[str, list[str]] | None = None
        for tr in tbl.findall(".//TR"):
            cells = _get_cells(tr)
            label = None
            nums: list[int] = []
            value_cells: list[str] = []
            for cell in cells:
                if label is None and _HANGUL_RE.search(cell):
                    label = cell.strip()
                    continue
                if label is None:
                    continue
                value_cells.append(cell.strip())
                v = parse_displayed(cell)
                if v is not None:
                    nums.append(v)
            # ★R174(2026-09-25) — 당기 첫 값 칸이 '-'(발생 없음)이면 0 도 후보다. any-column
            #   판독은 숫자 칸만 후보로 삼아, 당기 '-'·전기 금액인 행(패션플랫폼 01101041 2017Q3
            #   별도 재무활동현금흐름 `-, -, -, 11,827,416,000`)에서 DB 의 정답 0 과 절대 맞지
            #   않았다(148건 트리아지, DB=0 유형 195필드). 첫 값 칸만 본다 — 주석 열이면 그다음 칸.
            #   2단(내역/합계) 서식은 당기 내역 칸이 공란이라(디와이디 01089378 2016Q3
            #   `'', '-', '', 14,765,347,500`) 공란을 건너뛴 **첫 비공란** 칸을 본다.
            vals = value_cells[1:] if (len(value_cells) > 1 and table_has_note
                                       and _NOTE_ONLY_RE.match(value_cells[0])) else value_cells
            if _NOTE_SPLIT_CELLS and vals is value_cells and len(vals) > 1 and table_has_note \
                    and _is_multi_note_ref(vals[0]):
                # a multi-note reference wrapped over two lines ('5, 6, 7, 10\n, 36') is longer than
                # _NOTE_ONLY_RE allows, so the dash cell after it was never seen as the first value cell
                vals = vals[1:]
            first = next((v for v in vals if v), "")
            if first in _DASH_CELLS:
                nums.append(0)
            elif _DASH_OTHER_CURRENT_CELLS:
                # the current period is not always the first value cell: an oldest-first table (2013 | 2014 | 2015)
                # ends with it, a 3-month | cumulative table has it second, so a dash there is a printed zero too
                filled = [v for v in vals if v]
                if len(filled) > 1 and (filled[1] in _DASH_CELLS or filled[-1] in _DASH_CELLS):
                    nums.append(0)
            if not label or not nums:
                continue
            if stmt == "BS" and le_row is None and _LE_TOTAL_RE.fullmatch(re.sub(r"\s+", "", label)):
                le_row = (label, value_cells)
            mapping = mapper.map(label, fs_section=fs_section)
            canon = mapping.account_code
            if canon == "bs.total_assets" and assets_cells is None:
                assets_cells = value_cells
            if not canon or canon.startswith("unknown."):
                continue
            if _statement_of(canon) != stmt:
                continue
            if canon == "is.tax_expense" and "차감전" in label:
                continue  # 세전이익 오매핑 가드
            for v in nums:
                # ★ dedup 키는 표시값(v)이 아니라 won 환산값으로(단위만 다른 중복표가 표시값 같아도
                # won 다름 → 잘못된 단위표가 올바른 표 가리는 ×10^6 false-fail 방지, 아이티센씨티에스).
                # ★2026-09-01 Phase 4(계층2 GC §4-3) 전수재감사로 발견 — `label` 을 키에서
                # 빼면 **서로 다른 라벨이 같은 canonical 로 매핑되고 우연히 같은 값(특히 0,
                # 이번 분기 미발생 조정항목에서 흔함)** 일 때 나중 라벨의 FaceLine 이 통째로
                # 스킵된다. 구 Track B(canonical 값-집합 대조, fact_v2)에선 어차피 canonical
                # 단위로만 비교해서 무해했지만, Phase 2(라벨 기반 대조로 통일, `line_audit.py`)
                # 이후엔 그 라벨의 정답 후보 자체가 사라져 허위 VALUE_DIFF 를 낸다(전수재감사
                # 표본 60건 중 48건, 80%가 이 메커니즘으로 확인 — [[feedback-verify-against-
                # source]]). `label` 을 키에 추가해도 원래 취지(같은 라벨의 진짜 중복 표 억제)
                # 는 그대로 지켜지고, 서로 다른 라벨 간의 부당한 상호 억제만 없앤다 —
                # Phase A(`audit_fields`)엔 후보가 늘어나기만 하므로 단조 안전(R35 선례와
                # 같은 논리, pass→fail 방향 회귀 불가).
                won = v * (10 ** (-adecimal)) if adecimal < 0 else v
                key = (canon, basis, label, won)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(FaceLine(
                    statement=stmt, basis=basis, acode=label[:80], canonical=canon,
                    label=label[:80], displayed_value=v, adecimal=adecimal,
                    is_cumulative=True, from_gapfill=from_gapfill,
                ))
        if (_BLANK_TOTAL_ASSETS_USES_LE and assets_cells and le_row
                and _current_cell_blank(assets_cells, le_row[1])):
            label, cells = le_row
            current = next(v for v in map(parse_displayed, cells) if v is not None)
            lines.append(FaceLine(
                statement=stmt, basis=basis, acode=label[:80], canonical="bs.total_assets",
                label=label[:80], displayed_value=current, adecimal=adecimal,
                is_cumulative=True, from_gapfill=from_gapfill,
            ))

    # ── DART 섹션 기반 본문표 식별 (추출기와 공유, 단일 진실원) ──
    fin_type = _detect_fin_type(root, file_path=file_path)
    groups = _detect_body_statement_tables(root, fin_type)
    for section_code, tables_with_unit in groups.items():
        stmt = section_code.split("_")[0]
        if stmt not in ("BS", "IS", "CF"):
            continue   # SCE 등은 이 감사 대상 아님(include_sce=False 라 기본은 안 나오지만 방어)
        basis = "consolidated" if section_code.endswith("_C") else "separate"
        for tbl, unit, _kind in tables_with_unit:
            # 단위: 섹션 그룹이 이미 준 것 우선, 없으면 표 자기 선언으로 재시도(추측 금지 —
            # strict 추출기와 동일, Phase A §3-C). 둘 다 없으면 스킵.
            u = unit if unit is not None else declared_unit(tbl)
            if u is None and _FX_TEXT_TABLES:
                # A table declared in a foreign currency only ('(단위 : USD)') is read in the
                # printed currency, like report_lines stores it (unit_source='fx_declared'):
                # the DB row is compared with the printed amount, not with a won conversion.
                from fin2.extract.text import declaration_text, inherited_declaration_text
                from fin2.extract.units import ColumnUnits, FX_ONLY
                cu = ColumnUnits.from_declaration(
                    declaration_text(tbl) or inherited_declaration_text(tbl))
                if cu.kind == FX_ONLY:
                    u = cu.fx_mult
            if u is None:
                continue
            _read_table(tbl, basis, stmt, u)
    return lines


def _supplement_with_text(a_lines: list[FaceLine], file_path: str | Path,
                          root=None) -> list[FaceLine]:
    """Track A 라인에 Track B(텍스트) face 라인을 **보충** 병합한다.

    배경: 일부 보고서(지주·하이브리드)는 BS/CF 는 XBRL ACODE 로 태깅하나 **IS(손익) face 는
    텍스트표만** 제공 → Track A 만 읽으면 매출/순이익이 통째로 빠져 LABEL_UNMATCHED(pending).
    Track A 가 못 잡은 계정의 텍스트 라인을 합치면 그 값이 보고서에 실재함을 검증할 수 있다.

    안전성(단조성): 추가하는 Track B 라인은 모두 from_gapfill=True 로 표시 → 그 계정에 Track A
    후보가 없던 경우(LABEL_UNMATCHED)의 불일치는 GAPFILL_UNVERIFIED(pending)로 남고 **fail 로
    승격되지 않는다**. 후보 추가는 매칭 기회만 늘릴 뿐 기존 매칭을 없애지 못한다 → fail=0 보존.

    성능: Track A 가 BS/IS/CF **3개 statement 를 모두** 커버하면(각 ≥1 canonical 라인) 보충해도
    얻을 게 없으므로 텍스트 재파싱을 건너뛴다(완전한 Track A=대다수 → 이중 파싱 회피). 하나라도
    누락된 하이브리드(지주·금융 등 IS 텍스트표) 보고서에서만 Track B 를 읽는다.
    """
    covered = {_statement_of(ln.canonical) for ln in a_lines if ln.canonical}
    covered.discard(None)
    if {"BS", "IS", "CF"} <= covered:
        return a_lines
    try:
        b_lines = read_report_face_text(file_path, root=root)
    except (FileNotFoundError, OSError):
        return a_lines
    if not b_lines:
        return a_lines
    a_keys = {(ln.canonical, ln.basis, ln.amount_won) for ln in a_lines}
    for bl in b_lines:
        if (bl.canonical, bl.basis, bl.amount_won) in a_keys:
            continue
        bl.from_gapfill = True
        a_lines.append(bl)
    return a_lines


def _apply_proved_unit_overrides(lines: list[FaceLine], file_path: str | Path) -> list[FaceLine]:
    """★R174(2026-09-25) — Gate B 가 계층2 와 **같은 자기모순 단위 교정**을 따른다.

    R132(수기)·R169(타 필링 동일값 대조로 증명)는 "(단위: 백만원)"을 선언했지만 셀이 이미 원인
    (rcept, 섹션)을 확정한 목록이다. Gate B 판독기는 셀의 ADECIMAL(−6)·선언 단위를 그대로 믿어
    그 필링들에서 기준값이 ×10⁶ 로 부풀었다 — DB 가 맞는데 fail_b 가 났다(00161116 2021H1 ·
    00201131 2019Q3 · 00679314 2017H1, 148건 트리아지). 이 목록은 문서 밖 증거(다른 필링의 같은
    금액)로 확정된 것이라 "독자 재파싱" 원칙과 충돌하지 않는다 — 선언을 믿으면 틀린다는 게
    이미 증명된 섹션만 바꾼다. 섹션 = statement + basis(연결 C / 별도 S)."""
    from fin2.extract.report_lines import _unit_override
    rcept = Path(file_path).stem
    for line in lines:
        if not line.basis:
            continue
        side = 'C' if line.basis == 'consolidated' else 'S'
        if line.statement:
            ov = _unit_override(rcept, f"{line.statement}_{side}")
        else:
            # An unmapped account (statement unknown) is scaled like its sibling
            # sections when every proven section of that basis agrees on one multiplier.
            ovs = {o[0] for o in (_unit_override(rcept, f"{st}_{side}")
                                  for st in ("BS", "IS", "CF", "SCE")) if o is not None}
            ov = (ovs.pop(),) if len(ovs) == 1 else None
        if ov is not None:
            line.adecimal = _adecimal_from_unit(ov[0])
    return lines


def read_report_face(file_path: str | Path) -> list[FaceLine]:
    """Track A 우선(+텍스트 보충), 0행이면 Track B(텍스트) 폴백. 감사 러너의 단일 진입점."""
    # ③ Fix 2 — 파일을 1회만 파싱해 두 reader 가 공유한다(read_report_face_xbrl 참고).
    root = _parse_xml_file(Path(file_path))
    if root is None:
        return []
    lines = read_report_face_xbrl(file_path, root=root)
    if lines:
        lines = _supplement_with_text(lines, file_path, root=root)
    else:
        lines = read_report_face_text(file_path, root=root)
    return _apply_proved_unit_overrides(_with_ni_attribution_text_fallback(lines, root), file_path)


def read_report_face_xbrl_zip(
    zip_path: str | Path, *, corp_code: str, rcept_no: str,
    report_fiscal_year: int, report_fiscal_period: str,
    period_end_date=None,
) -> list[FaceLine]:
    """Track D(XBRL_INSTANCE zip) face 재추출 — P3-1 그룹③-b(2026-08-20).

    배경: 일부 filing 은 `download_tasks` 에 `xbrl_zip` 파일타입만 completed 로 등록되고
    `xml`(document.xml)이 없다(전사 1,639건, 2015~2019 집중 — DART 가 그 시기 이 filing 들에
    document.xml 자체를 애초에 제공하지 않는 것으로 실측 확인, 재다운로드 30/30 전부 [014]
    회복 0건). `read_report_face_tracked()`가 `.xml`/`.pdf` 만 열 수 있어 이런 filing 은
    `SOURCE_NOT_TRACK_A`(pending)로 떨어진다 — 하지만 std_v3 자체는 **데이터 갭이 아니다**:
    R10(`fin2/extract/report_lines_xbrl.py::extract_report_lines_xbrl()`, XBRL_INSTANCE zip
    전용 파서)가 daily 파이프라인에서 이미 zip 을 정상 처리해 report_lines/std_v3 에 값이
    들어가 있다(실측: 오리엔탈정공 2015Q3 매출 131,915,704,465 등, 7개사 29건 전건 확인).
    즉 이 함수가 메우는 건 std_v3 결함이 아니라 **감사기의 대조 경로 부재**(그룹①/R35 와
    동류) — face_audit 나머지 트랙(A/B/C)이 전부 "원본을 감사 시점에 독자 재파싱"하는 것과
    같은 관례로, R10 을 감사 시점에 재호출해 zip 을 다시 연다(저장된 report_lines 를 읽지
    않음 — 모듈 docstring의 "표준화 파이프라인과 독립" 원칙 유지, 단 R10 자체의 추출 버그는
    이 경로로는 못 잡는다는 잔여 한계가 있음. 상세 트레이드오프 =
    `docs/plans/p3_1_cause_a_group23_remediation_design_2026-08-20.md` §3).

    canonical 은 report_lines 에 없다(계층2는 canonical 미보유가 설계) — Track B
    (`read_report_face_text`)와 동일하게 `account_mapper` 텍스트 매핑을 쓴다. R10 이 이미
    라벨 카탈로그(`lab_*.xml`)로 해석한 한글 라벨이라 Track B 입력과 동질적.

    col_index=0(당기)·adecimal=None(R10 이 이미 원 단위로 환산 완료, 스케일 재처리 불필요)만
    채택. period_end_date 없으면 R10 자체가 `[]`(col0 판정 불가, 추측 금지)를 반환한다.
    """
    from fin2.extract.report_lines_xbrl import extract_report_lines_xbrl
    from parser.common.account_mapper import get_mapper

    try:
        rows = extract_report_lines_xbrl(
            zip_path, rcept_no=rcept_no, corp_code=corp_code,
            report_fiscal_year=report_fiscal_year, report_fiscal_period=report_fiscal_period,
            period_end_date=period_end_date,
        )
    except (FileNotFoundError, OSError):
        return []
    mapper = get_mapper()
    lines: list[FaceLine] = []
    for r in rows:
        if r.col_index != 0 or r.value_won is None:
            continue
        mapping = mapper.map(r.label_raw, fs_section=r.statement.lower())
        canon = mapping.account_code
        if not canon or canon.startswith("unknown."):
            continue
        lines.append(FaceLine(
            statement=r.statement, basis=r.basis, acode=r.label_raw[:80],
            canonical=canon, label=r.label_raw[:80],
            displayed_value=r.value_won, adecimal=None,
            is_cumulative=r.is_cumulative, from_gapfill=False,
        ))
    return lines


def read_report_face_tracked(file_path: str | Path,
                             all_cols: bool = False) -> tuple[list[FaceLine], str | None]:
    """read_report_face 와 동일하되 **어느 track 으로 읽었는지** 함께 반환.

    track = "A"(XBRL) / "B"(텍스트) / "C"(PDF) / None(0행).
    promote 게이트가 fail 의 신뢰도(Track A=확정버그 / B·C=휴리스틱)를 구분하는 데 쓴다.
    all_cols=True: 비교컬럼 폴백 행 검증용으로 Track A 전 컬럼 포함(Track B 는 본래 전 셀 읽음).
    """
    # PDF-only 보고서(.pdf source) → Track C 독립 reader. PDF 라인은 from_gapfill → 불일치 pending.
    if str(file_path).lower().endswith(".pdf"):
        lines = read_report_face_pdf(file_path)
        return (lines, "C") if lines else ([], None)
    # ③ Fix 2 — 이 파일을 1회만 파싱해 XBRL/텍스트 reader 가 공유한다. 예전엔 각자 파싱해
    # 필링당 1.90회(측정 2026-08-17) 파싱했고 그 76%가 sanitize_dart_xml 이었다.
    # 파싱 실패(None)면 아래 두 reader 모두 [] 를 냈으므로 조기 반환이 기존과 동치.
    root = _parse_xml_file(Path(file_path))
    if root is None:
        return [], None
    lines = read_report_face_xbrl(file_path, all_cols=all_cols, root=root)
    if lines:
        # 텍스트 보충: Track A 가 못 잡은 계정(IS face 텍스트표 등)을 Track B 라인으로 보충.
        # all_cols(비교행)도 보충 — Track B 는 행 내 전 셀(전기/전전기 포함)을 any-column 으로
        # 읽으므로 비교컬럼 대조에 그대로 부합. 비교행 분기는 불일치를 fail 로 승격하지 않음
        # (COMPARATIVE_ROW pending) → 후보 추가는 매칭만 늘려 단조 개선.
        lines = _supplement_with_text(lines, file_path, root=root)
        return _apply_proved_unit_overrides(_with_ni_attribution_text_fallback(lines, root), file_path), "A"
    lines = read_report_face_text(file_path, root=root)
    if lines:
        # R35 — Track B 가 이미 전체를 읽었어도(예: '지배주주지분' 짧은 라벨은 account_mapper
        # 가 의도적으로 안 잡음, 함수 docstring 참고) 이 개념만 빠질 수 있다 → 트랙 자체는
        # 그대로 "B"(이미 Track B 였으므로 신뢰도 격하 없음), 후보만 가산.
        return _apply_proved_unit_overrides(_with_ni_attribution_text_fallback(lines, root), file_path), "B"
    return [], None


def read_report_face_pdf(file_path: str | Path) -> list[FaceLine]:
    """Track C(PDF) 보고서의 본문 재무제표 face 라인을 **독립** 재추출(감사용).

    독립성: 추출기(`fin2.extract.pdf.extract_pdf_facts`)는 행에서 col0(당기 1개 셀)만 취하지만,
    감사 reader 는 같은 본문표에서 **행 내 모든 숫자 셀(any-column)**을 후보로 읽는다 → std 값이
    그 계정 라인의 어느 컬럼과든 일치하는지 검증(추출기의 컬럼 선택 오류를 잡는다). 숫자 파싱은
    감사 자체 `parse_displayed` 사용. 라인은 from_gapfill=True → 불일치는 GAPFILL_UNVERIFIED
    (pending)로 남고 **fail 로 승격 안 됨**(fail=0 보존). 통계표 식별(앵커·단위)은 추출기와 공유.
    """
    from fin2.extract.pdf import (
        _read_pdf_text, _find_anchors, _iter_data_lines,
        _region_has_anchor_labels, _adecimal_from_unit,
    )
    from parser.common.account_mapper import get_mapper

    text = _read_pdf_text(file_path)
    if not text:
        return []
    anchors = _find_anchors(text)
    if not anchors:
        return []
    mapper = get_mapper()
    lines: list[FaceLine] = []
    seen: set[tuple] = set()
    for i, anc in enumerate(anchors):
        if anc.statement == "SCE":
            continue
        end = anchors[i + 1].start if i + 1 < len(anchors) else len(text)
        region = text[anc.start:end]
        if not _region_has_anchor_labels(region, anc.statement):
            continue
        adecimal = _adecimal_from_unit(anc.unit)
        fs_section = anc.statement.lower()
        for label, nums in _iter_data_lines(region):
            mapping = mapper.map(label, fs_section=fs_section)
            canon = mapping.account_code
            if not canon or canon.startswith("unknown."):
                continue
            if _statement_of(canon) != anc.statement:
                continue
            if canon == "is.tax_expense" and "차감전" in label:
                continue
            for v in nums:                       # ★ any-column(추출기 col0 선택과 독립)
                won = v * (10 ** (-adecimal)) if adecimal < 0 else v
                key = (canon, anc.basis, won)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(FaceLine(
                    statement=anc.statement, basis=anc.basis, acode=label[:80],
                    canonical=canon, label=label[:80], displayed_value=v,
                    adecimal=adecimal, is_cumulative=True, from_gapfill=True,
                ))
    return lines


# ── 감사 비교 ───────────────────────────────────────────────────────────────

@dataclass
class FieldAudit:
    field: str
    canonical: str
    db_amount_won: int
    match: bool
    reason: str | None          # None=match. VALUE_DIFF/LABEL_UNMATCHED/...
    report_value_won: int | None  # 가장 가까운 보고서 라인의 won 값(진단)
    evidence: str | None = None   # 증거강도(②, 아래 EVIDENCE_* 참고). match=True 에만 채움.


# ── 증거강도 등급(② Gate B 증거강도 재정의 Phase 1,
# docs/plans/gateb_evidence_grade_redesign_2026-08-17.md §3) ────────────────
# 판정(match/reason)과 증거강도를 분리하는 축 2. E1~E5 는 약해지는 순서 — E4(항등식)를
# E5(휴리스틱)보다 위에 두는 이유: 항등식은 원문 성분값으로 재계산해 맞춘 것이라 근거가
# 문서에 있고, 휴리스틱은 표 선택 자체가 불확실하다(from_gapfill, §1-B 경로 8).
# M1/M2 는 mismatch(VALUE_DIFF)용. 게이팅은 여전히 보고서 트랙(A/B/C) 기준이고, M2_WEAK
# 만 fail_a 승격을 막는 좁은 예외로 쓰인다(Phase 4-A', gate_status_for_row() 참고).
# E1~E5 는 전부 계측 전용 — 어떤 게이팅에도 관여하지 않는다.
EVIDENCE_E1_EXACT = "E1_EXACT"           # 원문 face 라인 값과 정확 일치
EVIDENCE_E2_SIGN = "E2_SIGN"             # 절대값 일치, 부호만 다름(표준화 규약)
EVIDENCE_E3_ROUNDING = "E3_ROUNDING"     # 표시단위 1단위 이내(발행사 반올림)
EVIDENCE_E4_IDENTITY = "E4_IDENTITY"     # 회계 항등식으로 재구성해 일치
EVIDENCE_E5_HEURISTIC = "E5_HEURISTIC"   # 저신뢰 리더 후보(from_gapfill)와 일치
EVIDENCE_M1_STRONG = "M1_STRONG"         # 불일치 — 최근접 후보가 non-gapfill(강한 반증)
EVIDENCE_M2_WEAK = "M2_WEAK"             # 불일치 — 최근접 후보가 from_gapfill(약한 반증)


# 감사 상태(field·row 레벨). PASS/FAIL 만 promote 게이트에 반영,
# PENDING_* 는 iteration 1 범위 밖(차단도 통과도 아님 — 후속 백엔드가 처리).
STATUS_PASS = "pass"
STATUS_FAIL = "fail"          # Track A own-report col0 에 계정 라인 존재하나 값 불일치(진짜 오류)
STATUS_PENDING = "pending"    # 아직 감사 불가(범위 밖)

# field reason → 분류
_FAIL_REASONS = {"VALUE_DIFF"}
_PENDING_REASONS = {"COMPARATIVE_ROW", "SOURCE_NOT_TRACK_A", "LABEL_UNMATCHED",
                    "GAPFILL_UNVERIFIED", "COGS_SGA_CONCEPT_MISMATCH",
                    "FX_PRESENTATION_CURRENCY", "DERIVED_COMPONENTS_UNVERIFIED"}

# ★R25 §2-A 옵션 B(2026-08-15, 설계문서 `docs/plans/gate_b_facereader_controlling_ni_fix_
# design_2026-08-15.md`) — 두산밥캣(01032486) 연결재무제표는 표시통화가 원화가 아니라
# USD(원문 각주: "지배기업의 기능통화는 원화이나 연결재무제표는 달러로 표시"). Track A 는
# XBRL ADECIMAL 로 단위만 환산하고 통화는 검사하지 않아 USD 원값을 그대로 원화로 취급 →
# report_won 이 구조적으로 전부 어긋난다(단일 필드 버그가 아니라 그 필링 전체가 스케일이
# 다름). std_v3(db_won)은 DART 필수 별첨 "원화기준 재무정보"(서울외국환중개 매매기준율
# 환산표)를 정확히 읽어와 이미 원문대조 완료(설계문서 §1-A, 6/6행 백만원 단위까지 일치) —
# 값 오류가 아니라 비교 자체가 성립하지 않는 케이스라 정상 대조를 건너뛰고 행 전체를
# pending 처리한다(fail 아님, 감사 범위 밖). 별도(separate) 재무제표는 원화 그대로라
# basis='consolidated' 행만 대상. 전수 스캔(NAS+SD카드 교차검증) 결과 이 메커니즘의
# 유니버스 내 대상은 두산밥캣 1개사·6행뿐(나머지 4개사는 외국기업 제외 정책 대상으로
# corporations/face_audit 자체에 행이 없음, 설계문서 §2-A 표).
_FX_PRESENTATION_CURRENCY_KEYS: frozenset[tuple[str, int, str, str]] = frozenset({
    ("01032486", 2024, "FY", "consolidated"),
    ("01032486", 2025, "FY", "consolidated"),
    ("01032486", 2025, "H1", "consolidated"),
    ("01032486", 2025, "Q1", "consolidated"),
    ("01032486", 2025, "Q3", "consolidated"),
    ("01032486", 2026, "Q1", "consolidated"),
    ("01032486", 2026, "H1", "consolidated"),  # 2026-08-27, 클러스터B(482건 백로그) 카탈로그 갱신
})

# ★R21 Phase 3(a)(2026-08-15, 사용자 결정) — 이 4개사는 XBRL `ifrs-full_CostOfSales`가
# 순수 COGS가 아니라 **COGS+SGA 결합 총계**에 태깅돼 있다(`docs/plans/is_sga_cogs_holding_
# co_label_mismap_plan_2026-08-15.md` §3). `is.cogs`(std)를 아무리 정확히 계산해도(순수
# COGS) report_won(결합 총계)과 구조적으로 못 맞는다 — std_v3 데이터 버그가 아니라 비교
# **개념 자체가 다른** 케이스라 pending 처리한다(값 오류 감사가 아니라 감사 범위 밖 표시).
# (b)(cogs+sga 합을 report_won과 비교)는 4개사 중 두산 1개사만 SGA XBRL개념이 태깅돼
# 적용 가능하고 나머지 3개사는 그 개념 자체가 없어 채택 안 함(plan Phase 3 결정 근거 참고).
# 키는 (corp_code, fiscal_year, fiscal_period, basis) 4-튜플 — R16~R21 override와 같은
# 원칙(curated, 블랭킷 금지). Probe(`scripts/probe_gateb_cogs_concept_mismatch_2026-08-15.py`)
# 로 확정한 14건 전부 `report_won == is.cogs + is.sga`(±1) 항등식 실측 확인 완료.
_COGS_CONCEPT_MISMATCH_KEYS: frozenset[tuple[str, int, str, str]] = frozenset({
    ("00108940", 2025, "FY", "separate"),
    ("00108940", 2026, "Q1", "separate"),
    ("00117212", 2024, "FY", "separate"),
    ("00117212", 2025, "FY", "separate"),
    ("00117212", 2025, "H1", "separate"),
    ("00117212", 2025, "Q1", "separate"),
    ("00117212", 2025, "Q3", "separate"),
    ("00117212", 2026, "Q1", "separate"),
    ("00143527", 2024, "FY", "consolidated"),
    ("00143527", 2025, "H1", "consolidated"),
    ("00143527", 2025, "Q1", "consolidated"),
    ("00143527", 2025, "Q3", "consolidated"),
    ("00163673", 2025, "H1", "consolidated"),
    ("00163673", 2025, "Q3", "consolidated"),
})

# ★R23(2026-08-15) — concept_map.py 갭 5종 추가(trade_payables) 부수발견: 아이텍(00626011)
# 2025FY separate 는 std_v3 자체에 진짜 버그가 있다(trade_payables=0 저장, 원문은
# 5,068,265,299원 — `ifrs-full_TradeAndOtherCurrentPayables` separate 라인). 새로 매핑한
# `ifrs-full_NoncurrentPayables`가 이 필링에서 우연히 값=0(정상적인 비유동 매입채무 무)이라,
# `won_vals`(멤버십 대조)에 0 이 섞여 db_won=0 과 우연히 일치 → **진짜 버그가 가짜 PASS로
# 가려짐**(수정 전엔 fail_a 로 정확히 잡히고 있었음). curated 키의 그 행에서만 값=0 후보를
# 제외해 기존 fail_a 노출을 보존한다(148건 중 db_won==0 인 유일 케이스, 전수 확인 완료 —
# `scripts/probe_gateb_reader_concept_gap_2026-08-15.py` 결과 CSV).
_TRADE_PAYABLES_ZERO_MATCH_EXCLUDE_KEYS: frozenset[tuple[str, int, str, str]] = frozenset({
    ("00626011", 2025, "FY", "separate"),
})

# ★R56(2026-08-29, docs/plans/gateb_trade_payables_classC_faceaudit_acode_label_swap_
# design_2026-08-29.md) — 갤럭시아에스엠(00129554) 2026H1 연결 BS 원문 필자가 라벨과 acode를
# 서로 바꿔 태깅했다(원문대조 확인, L3260-3282): "단기매입채무" 라인(정상 alias 등록됨,
# 매입채무 계열)에 엉뚱한 acode(ifrs-full_OtherCurrentFinancialLiabilities)를, 매입채무와
# 무관한 "기타유동채무" 라인에 표준 매입채무 acode(ifrs-full_TradeAndOtherCurrentPayables)를
# 붙였다(전기 비교컬럼도 동일 패턴 — 체계적 오태깅). 별도(separate) 기준(L9398)엔 같은 금액
# (172,864,613)이 정상 alias(dart_ShortTermTradePayables)로 "단기매입채무"에 태깅돼 있어
# 교차확인됨 — 172,864,613이 진짜 정답. std_v3(라벨 기준 AccountMapper)는 이를 정확히 잡았고
# (db_won=172,864,613), face_audit(acode 기준)만 오태깅된 acode 값(1,483,956,477)을 후보로
# 오채택해 false VALUE_DIFF. 별도(separate) basis 는 dart_ShortTermTradePayables 정상후보가
# 함께 있어 membership 대조로 이미 PASS(회귀 위험 없음) — consolidated 만 영향.
# 이 필링 1건만 curated 예외로 그 오태깅 acode 의 후보를 배제한다(일반 라벨힌트 가드 대신
# 최소범위 — 다른 회사 acode 신뢰도는 전혀 건드리지 않음). 배제 후 정답 라벨("단기매입채무")은
# 정상 acode 가 없어 후보 자체가 없으므로 LABEL_UNMATCHED(pending)로 남는다 — fail_a 만 해소.
_TRADE_PAYABLES_ACODE_LABEL_SWAP_KEYS: frozenset[tuple[str, int, str, str]] = frozenset({
    ("00129554", 2026, "H1", "consolidated"),
})


@dataclass
class RowAudit:
    """std_v2 한 행(corp,fy,fp,basis)의 감사 롤업."""
    status: str                 # pass/fail/pending
    n_pass: int
    n_fail: int
    n_pending: int
    fields: list[FieldAudit]
    fail_fields: list[str]


# ── promote gate_status (task #5) ────────────────────────────────────────────
# 뷰 게이팅용 상태. fail 은 source track 으로 신뢰도 분리:
#   fail_a = Track A(XBRL ADECIMAL 권위) 값불일치 = **확정 버그** → 메인뷰 차단.
#   fail_b = Track B(텍스트 reader 휴리스틱) 값불일치 = false-fail 가능 → 메인뷰 노출·REVIEW.
#   (예외 1건: Track A 라도 최근접 후보가 gapfill(M2_WEAK)이면 fail_a 로 안 센다 — Phase 4-A')
GATE_PASS = "pass"
GATE_FAIL_A = "fail_a"
GATE_FAIL_B = "fail_b"
GATE_PENDING = "pending"


def gate_status_for_row(ra: RowAudit, fail_field_tracks: dict[str, str]) -> str:
    """RowAudit + 실패필드별 track('A'/'B') → promote gate_status.

    pass→pass / pending→pending / fail→ 실패필드 track 중 하나라도 'A' 면 fail_a(확정버그),
    아니면 fail_b(Track B 휴리스틱). track 미상(None/누락)은 보수적으로 'A' 취급(차단).

    ★② Phase 4-A'(2026-08-18, docs/plans/gateb_evidence_grade_redesign_2026-08-17.md §6
    개정) — 위 track 축은 그대로 두되, **§1-A 부수결함 한 가지만** 좁게 봉합한다:
    Track A 보고서라도 그 필드의 최근접 후보가 gapfill(휴리스틱 텍스트 보충)이면
    (`EVIDENCE_M2_WEAK`) 증거가 휴리스틱인데 등급만 최고신뢰인 모순이므로 fail_a 로
    세지 않는다. 축 자체를 evidence 로 **교체하지는 않는다**(교체하면 순수 Track B 로
    읽힌 fail_b 603행이 전부 M1_STRONG 이라 차단으로 흡수돼 REVIEW 등급이 소멸 —
    Phase 2 census 실측). `evidence` 가 None 인 불일치(§1-B 경로 9: R32 파생 재구성
    후 불일치는 단일 최근접 후보가 없어 M1/M2 판정 자체가 성립 안 함)는 보수적으로
    기존과 동일하게 차단 쪽으로 센다.

    ★③ P3-1 그룹③-b(2026-08-20, `read_report_face_xbrl_zip()` 참고) — Track D(xbrl_zip
    재파싱)도 이 allowlist 에 추가. Track D 는 R10 파서를 감사 시점에 재호출할 뿐 문서 내
    별개 XBRL 태그를 직접 스캔하는 Track A 만큼 독립적이지 않다(R10 자체의 추출 버그는
    못 잡음, 설계문서 §3 트레이드오프 표 참고) — Track A 와 같은 최고신뢰(fail_a)를 주면
    방향이 거꾸로다. **여기 빠뜨리면 Track D 의 모든 불일치가 조용히 fail_a 로 오승격한다**
    (배선 필수 지점, 놓치기 가장 쉬움).
    """
    if ra.status == STATUS_PASS:
        return GATE_PASS
    if ra.status == STATUS_PENDING:
        return GATE_PENDING
    # fail: 실패필드 중 하나라도 Track A(또는 track 미상) → 확정버그로 차단.
    # Track B(텍스트)·C(PDF)·D(xbrl_zip 재파싱)는 휴리스틱/비완전독립 → fail_b(REVIEW).
    # (PDF 라인은 from_gapfill 이라 실제론 fail 미발생·pending 이지만 방어적으로 분류.)
    fail_evidence = {f.field: f.evidence for f in ra.fields if f.reason in _FAIL_REASONS}
    if any(fail_field_tracks.get(f) not in ("B", "C", "D")
           and fail_evidence.get(f) != EVIDENCE_M2_WEAK
           for f in ra.fail_fields):
        return GATE_FAIL_A
    return GATE_FAIL_B


def _statement_face(field: str, bs_face, is_face, cf_face) -> list:
    canon = STD_FIELD_CANONICAL.get(field, "")
    if canon.startswith("bs."):
        return bs_face
    if canon.startswith("is."):
        return is_face
    if canon.startswith("cf."):
        return cf_face
    return []


def audit_std_row(
    db_row: dict,
    *,
    basis: str,
    bs_face: list[FaceLine],
    is_face: list[FaceLine],
    cf_face: list[FaceLine],
    is_comparative: bool,
    fields: tuple[str, ...] | None = None,
) -> RowAudit:
    """
    std_v2 한 행을 statement 별 source face 와 대조하여 행 상태로 롤업.

    범위 게이팅(iteration 1):
      - 비교컬럼 폴백 행(is_comparative): 값이 후속 보고서 col1/2 에 있어 col0 감사 불가 → PENDING.
      - statement source 가 Track A 가 아니면(face 비어있음): 텍스트 백엔드 필요 → PENDING.
      - 그 외: col0 대조 → PASS / FAIL(VALUE_DIFF) / PENDING(LABEL_UNMATCHED).

    row status: 하나라도 FAIL → fail. FAIL 없고 PASS≥1 이며 PENDING 만 잔여 → pending if 모든 게
    pending, 아니면 in-scope 전부 pass 면 pass.
    """
    fields = fields or DIRECT_FIELDS
    interim = db_row.get("fiscal_period") in ("H1", "Q3")
    out: list[FieldAudit] = []
    row_key = (db_row.get("corp_code"), db_row.get("fiscal_year"),
               db_row.get("fiscal_period"), basis)
    if row_key in _FX_PRESENTATION_CURRENCY_KEYS:
        # R25 §2-A 옵션 B — 표시통화가 원화가 아닌 필링(위 _FX_PRESENTATION_CURRENCY_KEYS
        # 주석 참고). Track A 원값이 통화 자체가 달라 대조가 성립하지 않으므로, 정상
        # face 대조를 건너뛰고 행 전체를 pending 처리한다(fail 아님).
        for field in fields:
            canon = STD_FIELD_CANONICAL.get(field)
            if canon is None:
                continue
            if field in _CONSOLIDATED_ONLY and basis != "consolidated":
                continue
            val = db_row.get(field)
            if val is None:
                continue
            out.append(FieldAudit(field, canon, val, False, "FX_PRESENTATION_CURRENCY", None))
        n_pass = 0
        n_fail = 0
        n_pending = len(out)
        return RowAudit(STATUS_PENDING, n_pass, n_fail, n_pending, out, [])
    for field in fields:
        canon = STD_FIELD_CANONICAL.get(field)
        if canon is None:
            continue
        if field in _CONSOLIDATED_ONLY and basis != "consolidated":
            continue
        val = db_row.get(field)
        if val is None:
            continue
        if is_comparative:
            # 비교컬럼 폴백 행: 값이 후속 보고서 전기/전전기 컬럼에 있다 → all_cols face 와 any-column
            # 대조. 일치=PASS(검증). 불일치/미발견=COMPARATIVE_ROW(pending, **fail 아님**) — 비교컬럼은
            # 컬럼-연도 정밀대조가 약해 보수적으로 미검증 유지(fail=0 불변, 커버리지만 확장).
            face = _statement_face(field, bs_face, is_face, cf_face)
            if face:
                # 비교행은 any-column 대조(검증 약 tier, 불일치=pending) → interim 누적셀 필터를 풀어
                # 모든 컬럼·셀(3개월/누적 포함)을 후보로 본다. 비교 분기는 fail 을 내지 않으므로
                # 필터 완화는 매칭만 늘리는 단조 개선(fail=0 보존).
                for f in audit_fields(db_row, face, basis=basis, fields=(field,), interim=False):
                    out.append(f if f.match else
                               FieldAudit(field, canon, val, False, "COMPARATIVE_ROW", f.report_value_won))
            else:
                out.append(FieldAudit(field, canon, val, False, "COMPARATIVE_ROW", None))
            continue
        face = _statement_face(field, bs_face, is_face, cf_face)
        if not face:
            out.append(FieldAudit(field, canon, val, False, "SOURCE_NOT_TRACK_A", None))
            continue
        fa = audit_fields(db_row, face, basis=basis, fields=(field,), interim=interim)
        out.extend(fa)

    n_pass = sum(1 for f in out if f.match)
    n_fail = sum(1 for f in out if f.reason in _FAIL_REASONS)
    n_pending = sum(1 for f in out if f.reason in _PENDING_REASONS)
    fail_fields = [f.field for f in out if f.reason in _FAIL_REASONS]
    # 엄격 게이트(PRD §6/§8): pass = in-scope 전 계정 검증되어 모두 일치(fail·pending 0).
    # pending 이 하나라도 있으면 100% 인증 불가 → 행 전체 pending(차단도 아니나 promote 도 안 함).
    if n_fail:
        status = STATUS_FAIL
    elif n_pending == 0 and n_pass:
        status = STATUS_PASS
    else:
        status = STATUS_PENDING
    return RowAudit(status, n_pass, n_fail, n_pending, out, fail_fields)


# ★R32(2026-08-17) — 업종 프로파일 파생 revenue 검증(Gate B ① 설계문서
# `docs/plans/gateb_industry_derived_revenue_design_2026-08-17.md` Phase 2).
# std_v3.revenue 가 `fin2/layer3/industry_profiles.py::compose()` 로 합성된 행(연결 col0 에
# 단일 라인으로 존재하지 않음)은 성분(industry_lines JSONB)을 원문 face 에서 재확인한다 —
# 감사기가 프로파일 로직을 재구현하는 게 아니라, 계층3이 "이 성분들을 썼다"고 남긴 주장을
# 원문에서 그대로 확인하는 구조(§3-B). 성분 → canonical 매핑은 Phase 0 census(46개사 실측,
# `docs/qa/industry_profile_component_census_2026-08-17.md`)로 확정한 것만 쓴다.
#
# fee_revenue/interest_revenue/insurance_revenue/other_op_revenue/investment_revenue 는
# Track B(텍스트) 전용 canonical 을 account_maps/is_accounts.py 에 신설하지 않는다. 실측
# (동양생명 00117267 2023Q1 원문대조, 아래 회귀테스트로 고정)으로 확정: 그 사전은
# **Gate B 전용이 아니라 layer2/3 표준화 본체도 쓰는 공용 alias 사전**(concept_map.py 의
# XBRL ACODE 사전과 달리 "감사 전용" 안전판이 없음)이고, exact-alias 충돌이 없어도 3단계
# fuzzy/포함관계 매칭 때문에 새 exact alias 가 다른 라벨(예: "투자영업수익"이 "영업수익"의
# 부분문자열이라 fuzzy 로 is.revenue 에 잡히던 회사)을 가로채 std_v3 실값까지 흔들 수 있다.
# → 다섯 성분 전부 canonical 무관 raw value 검색(census 와 동일 기법, `_PROFILE_VALUE_
# FALLBACK_KEYS`)으로 검증한다. Track A(XBRL, concept_map.py)는 R23 로 이미 Gate B 전용임이
# 확정돼 있어(map_acode() 소비자 = face_audit.py/line_audit.py 뿐) 그쪽 canonical 은 유지.
_PROFILE_COMPONENT_CANONICALS: dict[str, tuple[str, ...]] = {
    "operating_income": ("is.operating_income", "is.operating_income_ifrs"),
    "sga": ("is.sga",),
    "interest_revenue": ("is.interest_revenue",),
    "fee_revenue": ("is.fee_revenue",),
    "other_op_revenue": ("is.other_op_revenue",),
    # dart_OperatingIncomeInsurance 는 기존에 is.operating_revenue_ins 로 매핑돼 있다
    # (rule_revenue_fallback 용, concept_map.py:101) — 재매핑하지 않고 여기서 둘 다 받는다.
    "insurance_revenue": ("is.insurance_revenue", "is.operating_revenue_ins"),
    "investment_revenue": ("is.investment_revenue",),
}
_PROFILE_VALUE_FALLBACK_KEYS: frozenset[str] = frozenset({
    "fee_revenue", "interest_revenue", "insurance_revenue",
    "other_op_revenue", "investment_revenue",
    "dividend_revenue",    # R450: separate statements of bank holdings
})


def _recompute_profile_revenue(industry_lines: dict, by_canon: dict[str, list],
                               face_lines: list[FaceLine], basis: str) -> tuple[int, dict] | None:
    """industry_lines 에 기록된 성분(profile/revenue_basis 제외)이 face 에 실재하는지 확인하고
    합산한다. 성분 하나라도 못 찾으면 None(= pending, fail 아님 — 검증 불가와 값불일치는 다름).
    """
    components = {k: v for k, v in industry_lines.items() if k not in ("profile", "revenue_basis")}
    if not components:
        return None
    all_is_won = {ln.amount_won for ln in face_lines
                  if ln.amount_won is not None and ln.statement in ("IS", None)
                  and ln.basis in (basis, None)}
    total = 0
    matched: dict[str, int] = {}
    for key, val in components.items():
        if val is None:
            return None
        canons = _PROFILE_COMPONENT_CANONICALS.get(key, ())
        cand_vals = {ln.amount_won for c in canons for ln in by_canon.get(c, [])
                     if ln.amount_won is not None}
        if val in cand_vals or -val in cand_vals:
            matched[key] = val
        elif key in _PROFILE_VALUE_FALLBACK_KEYS and (val in all_is_won or -val in all_is_won):
            matched[key] = val
        else:
            return None
        total += val
    return total, matched


def audit_fields(
    db_row: dict,
    face_lines: list[FaceLine],
    *,
    basis: str,
    fields: tuple[str, ...] | None = None,
    interim: bool = False,
) -> list[FieldAudit]:
    """
    std_v2 한 행(db_row, statement_type=basis)의 표준 필드 값들을 face_lines 와 대조.

    PASS = 그 계정 부류(canonical)의 보고서 라인 중 won 값이 정확히 일치하는 것이 존재.
    won 동치 = displayed × 10^(-adecimal). Track A 는 ADECIMAL 권위라 표시단위 일치와 동치.

    basis 일치는 face_line.basis 가 명시된 경우만 강제(미태깅 None 라인은 양쪽 허용).
    interim=True(H1/Q3): IS/CF 는 std_v2 가 누적(YTD)을 저장하므로 누적 셀(is_cumulative)만 후보.
    """
    fields = fields or DIRECT_FIELDS
    # canonical → 그 부류 보고서 라인의 won 값 집합
    by_canon: dict[str, list[FaceLine]] = {}
    for ln in face_lines:
        if ln.canonical is None:
            continue
        if ln.basis is not None and ln.basis != basis:
            continue
        # 반기/3분기 flow(IS/CF): std 는 누적값 → 누적 셀만 대조(3개월 셀 오매칭 방지).
        if interim and (ln.canonical.startswith("is.") or ln.canonical.startswith("cf.")) \
                and not ln.is_cumulative:
            continue
        by_canon.setdefault(ln.canonical, []).append(ln)

    results: list[FieldAudit] = []
    for field in fields:
        canon = STD_FIELD_CANONICAL.get(field)
        if canon is None:
            continue
        # 지배지분 필드는 연결에서만 face 라인 존재 — 별도는 감사 제외.
        if field in _CONSOLIDATED_ONLY and basis != "consolidated":
            continue
        val = db_row.get(field)
        if val is None:
            continue  # DB 에 값 없음 — 감사 대상 아님(누락은 별도 커버리지 이슈)
        if canon == "is.cogs" and (db_row.get("corp_code"), db_row.get("fiscal_year"),
                                    db_row.get("fiscal_period"), basis) in _COGS_CONCEPT_MISMATCH_KEYS:
            # R21 Phase 3(a, 2026-08-15) — 이 키는 XBRL 총계가 COGS+SGA 결합이라 report_won
            # 과 비교 개념 자체가 다르다(위 _COGS_CONCEPT_MISMATCH_KEYS 주석 참고). std_v3 값
            # 오류가 아니므로 정상 대조를 건너뛰고 pending 처리(감사 범위 밖).
            results.append(FieldAudit(field, canon, val, False,
                                      "COGS_SGA_CONCEPT_MISMATCH", None))
            continue
        cands = by_canon.get(canon, [])
        if canon == "is.cogs" and val not in {c.amount_won for c in cands}:
            # ★R21 additive-override identity check (2026-08-22, P1C 잔여회귀 조사 중 발견 —
            # 웅진 00143651 등, 지주회사형 K-GAAP). `fin2/standardize/rules.py`(R21,
            # `c287baf`)는 이런 회사의 std is.cogs 를 단일 '매출원가' 총계 라인이 아니라
            # '상품매출원가'+'용역매출원가' 두 소계의 **합**으로 저장한다(그 형식엔 결합 총계
            # 라인 자체가 없어서). face 라인 쪽은 이 정책을 몰라 두 소계(및 그 밑의 세부 라인,
            # 예: '당기상품매입액')를 전부 개별 is.cogs 후보로만 내놓는다 — 단일후보 대조가
            # 실패해 값불일치로 오탐한다(실측: db=414,719,025,438 vs 후보 중 아무거나 302~307B
            # 대로 불일치). 정답 조합(두 소계 합)이 하나라도 val 과 일치하면 그 조합을 채택 —
            # 세부 라인('당기상품매입액' 등)이 섞여 있어도 우연히 합이 맞을 위험은 조합 수가
            # 작고(보통 2~4개 후보) exact-won 일치를 요구해 무시 가능한 수준이다.
            from itertools import combinations
            vals = [c.amount_won for c in cands if c.amount_won is not None]
            combo_matched = any(
                sum(combo) == val
                for r in (2, 3) if len(vals) >= r
                for combo in combinations(vals, r)
            )
            if combo_matched:
                results.append(FieldAudit(field, canon, val, True, None,
                                          report_value_won=val, evidence=EVIDENCE_E4_IDENTITY))
                continue
        if canon == "bs.trade_payables" and (db_row.get("corp_code"), db_row.get("fiscal_year"),
                                              db_row.get("fiscal_period"), basis) in _TRADE_PAYABLES_ZERO_MATCH_EXCLUDE_KEYS:
            # R23 — 이 행은 값=0 후보와의 우연일치를 배제(위 _TRADE_PAYABLES_ZERO_MATCH_EXCLUDE_KEYS 참고).
            cands = [c for c in cands if c.amount_won != 0]
        if canon == "bs.trade_payables" and (db_row.get("corp_code"), db_row.get("fiscal_year"),
                                              db_row.get("fiscal_period"), basis) in _TRADE_PAYABLES_ACODE_LABEL_SWAP_KEYS:
            # R56 — 라벨-acode 뒤바뀜 필링(위 _TRADE_PAYABLES_ACODE_LABEL_SWAP_KEYS 참고),
            # 그 오태깅 acode(ifrs-full_TradeAndOtherCurrentPayables, 실제 라벨은 "기타유동채무")
            # 후보를 배제한다.
            cands = [c for c in cands if c.acode != "ifrs-full_TradeAndOtherCurrentPayables"]
        if canon == "bs.cash":
            # ★ P1C-2 cash+deposits identity check (2026-08-22) — rule_cash_with_deposits
            # (fin2/standardize/rules.py, 2026-07-18 사용자 확정)는 금융사(증권·보험) std
            # cash 를 현금성자산(bs.cash) + 예치금(bs.deposits) 합으로 저장한다. face 라인은
            # 원시 개념(현금성자산 단독, 또는 결합 라벨 bs.cash_deposits_combined)만 들고
            # 있어 아래 일반 대조(cands 직접비교)는 이 합산값을 VALUE_DIFF 로 오판한다
            # (Gate B 전수재감사 2026-08-22, cash 필드 999건 중 972건이 이 정의 공백).
            # 예치금 후보가 있을 때만, base(현금성 우선·없으면 결합값 대체) + 예치금 조합이
            # val 과 일치하는지 먼저 확인 — rule 자신의 base 선택 로직(§rule_cash_with_
            # deposits docstring)과 동일한 우선순위. 매칭 안 되면 아래 일반 경로로 폴백
            # (기존 PASS/FAIL 판정에 영향 없음 — 순수 additive).
            dep_vals = [ln.amount_won for ln in by_canon.get("bs.deposits", [])
                        if ln.amount_won is not None]
            combined_vals = [ln.amount_won for ln in by_canon.get("bs.cash_deposits_combined", [])
                              if ln.amount_won is not None]
            if dep_vals:
                base_vals = ([ln.amount_won for ln in cands if ln.amount_won is not None]
                             or combined_vals)
                if any(b + d == val for b in base_vals for d in dep_vals):
                    results.append(FieldAudit(field, canon, val, True, None,
                                              report_value_won=val, evidence=EVIDENCE_E4_IDENTITY))
                    continue
            elif combined_vals and val in combined_vals:
                # ★ 클러스터A 후속(2026-08-27, Gate B fail_a 482건 백로그) — 예치금이 별도
                # 라인(bs.deposits)으로 태깅되지 않고 결합 캡션(bs.cash_deposits_combined,
                # 예: dart_CashAndDuefromBanks "현금및예치금") 하나로만 존재하는 필링. rule_
                # cash_with_deposits 도 이 경우 base=combined 그대로 채택하므로(dep=0 가산),
                # 결합값이 std 값과 정확히 일치하면 직접 PASS(exact-won 만 허용, 우연일치 배제).
                results.append(FieldAudit(field, canon, val, True, None,
                                          report_value_won=val, evidence=EVIDENCE_E4_IDENTITY))
                continue
        if canon == "is.revenue":
            il = db_row.get("industry_lines") or {}
            # gross_fallback(§3-D) 행은 일반경로(공시 총계 그대로)로 이미 통과하므로 대상 밖.
            if il.get("profile") and not il.get("revenue_basis"):
                won_vals_direct = {c.amount_won for c in cands}
                if val not in won_vals_direct and -val not in won_vals_direct:
                    # ★R32 — 일반경로가 이미 통과하지 못한 경우에만 파생검증 시도(단조성,
                    # §3-D). 성분 전부 확인되면 재계산 합으로 대조, 하나라도 못 찾으면 pending.
                    recomputed = _recompute_profile_revenue(il, by_canon, face_lines, basis)
                    if recomputed is None:
                        results.append(FieldAudit(field, canon, val, False,
                                                  "DERIVED_COMPONENTS_UNVERIFIED", None))
                        continue
                    total, _matched = recomputed
                    if abs(total - val) <= 1:
                        results.append(FieldAudit(field, canon, val, True, None,
                                                  report_value_won=total, evidence=EVIDENCE_E4_IDENTITY))
                    else:
                        # 성분 합으로 재구성했는데도 불일치 — 단일 "최근접 후보"가 없어 M1/M2
                        # 판정이 성립하지 않는다(다중 성분 합산, §1-B 경로 9 는 M1/M2 범위 밖).
                        results.append(FieldAudit(field, canon, val, False, "VALUE_DIFF",
                                                  report_value_won=total))
                    continue
        if not cands and canon == "is.revenue":
            # ★ 매출액 단일 라인이 face 에 없고 std 가 매출원가+매출총이익 으로 파생된 경우
            # (revenue_from_cogs_gp 규칙). 회계 항등식 매출원가+매출총이익==매출액 → 보고서의
            # cogs·gross_profit 라인 합이 std 매출과 일치하면 보고서 충실 검증(PASS). 미일치=LABEL 유지.
            cogs = [ln.amount_won for ln in by_canon.get("is.cogs", []) if ln.amount_won is not None]
            gp = [ln.amount_won for ln in by_canon.get("is.gross_profit", []) if ln.amount_won is not None]
            if any(abs(c) + g == val for c in cogs for g in gp):
                results.append(FieldAudit(field, canon, val, True, None, report_value_won=val,
                                          evidence=EVIDENCE_E4_IDENTITY))
                continue
        if not cands and canon == "is.net_income":
            # ★ 총 당기순이익 라인이 IS face 에 깔끔히 안 잡히는 경우(보고서가 귀속분만 표기·
            # 3개월/누적 컬럼 깨짐) std=당기순이익 의 충실성을 보조 라인으로 검증:
            #   ① CF 간접법 시작 '당기순이익'(cf.net_income_cf, YTD=std 와 동일 누적기준)
            #   ② 지배+비지배 귀속 합(소수주주 없으면 지배=총NI)
            # 매칭=PASS(보고서에 값 실재 확인), 미매칭=아래 일반흐름(LABEL_UNMATCHED 유지) → fail 아님.
            alt = [ln.amount_won for ln in by_canon.get("cf.net_income_cf", [])
                   if ln.amount_won is not None]
            if val in alt or -val in alt:
                results.append(FieldAudit(field, canon, val, True, None, report_value_won=val,
                                          evidence=EVIDENCE_E4_IDENTITY))
                continue
            ctrl = [ln.amount_won for ln in by_canon.get("is.controlling_ni", [])
                    if ln.amount_won is not None]
            ncl = [ln.amount_won for ln in by_canon.get("is.noncontrolling_ni", [])
                   if ln.amount_won is not None] or [0]
            if any(c + n == val for c in ctrl for n in ncl):
                results.append(FieldAudit(field, canon, val, True, None, report_value_won=val,
                                          evidence=EVIDENCE_E4_IDENTITY))
                continue
        if not cands:
            results.append(FieldAudit(field, canon, val, False, "LABEL_UNMATCHED", None))
            continue
        won_vals = {ln.amount_won for ln in cands}
        # ★② Phase 1 — 축2(증거강도): cands 는 Track A 라인과 _supplement_with_text() 가
        # 보충한 from_gapfill(휴리스틱 텍스트) 라인이 섞여 있을 수 있다(§1-B 경로 8). 매칭이
        # non-gapfill 라인으로 성립하면 그 경로의 정식 등급(E1/E2), gapfill 라인으로만
        # 성립하면(non-gapfill 후보엔 그 값이 없음) E5_HEURISTIC — 매칭 판정 자체는 무변경,
        # 표시하는 등급만 나뉜다.
        won_vals_strict = {ln.amount_won for ln in cands if not ln.from_gapfill}
        if val in won_vals:
            ev = EVIDENCE_E1_EXACT if val in won_vals_strict else EVIDENCE_E5_HEURISTIC
            results.append(FieldAudit(field, canon, val, True, None,
                                      report_value_won=val, evidence=ev))
        elif -val in won_vals:
            # 부호만 반대 — std 의 비용/차감 정규화(매출원가·세금 등 양수화) vs 보고서 괄호표시.
            # 값(절대) 충실 → PASS(부호는 표준화 규약, 데이터 오류 아님).
            ev = EVIDENCE_E2_SIGN if -val in won_vals_strict else EVIDENCE_E5_HEURISTIC
            results.append(FieldAudit(field, canon, val, True, None,
                                      report_value_won=-val, evidence=ev))
        else:
            nearest = min(cands, key=lambda ln: abs((ln.amount_won or 0) - val))
            # ★ 표시단위 ±1 허용: 보고서 표시단위(10^-adecimal) 1단위 이내 차이는 발행사 자체
            # 반올림(예 CJ제일제당 XBRL: ProfitLoss vs 지배+비지배 1천원 불일치)·파생필드 라운딩
            # 으로, 표시단위 이하 검증불가(PRD)에 해당 → PASS. 실수준 오류(>1단위)만 VALUE_DIFF.
            nw = nearest.amount_won or 0
            tol = 10 ** (-nearest.adecimal) if (nearest.adecimal or 0) < 0 else 1
            matched_won = None
            matched_evidence = None
            if abs(nw - val) <= tol or abs(nw + val) <= tol:
                matched_won = nw
                # 최근접 후보 자체가 gapfill 이면 반올림 관용이 아니라 휴리스틱 근거.
                matched_evidence = EVIDENCE_E5_HEURISTIC if nearest.from_gapfill else EVIDENCE_E3_ROUNDING
            elif canon == "is.net_income":
                # ★ 총 당기순이익 라인이 보고서 본문에 깔끔히 안 나오는 경우(컬럼 깨짐·3개월만 표기)
                # std 는 지배+비지배 귀속 합으로 복원한다 → 보고서의 귀속 라인 합과 대조해 충실성 검증.
                ctrl = [l.amount_won for l in by_canon.get("is.controlling_ni", []) if l.amount_won is not None]
                ncl = [l.amount_won for l in by_canon.get("is.noncontrolling_ni", []) if l.amount_won is not None]
                ncl = ncl or [0]  # 비지배지분 라인 부재(소수주주 없음) → 총NI=지배지분.
                if any(abs(c + n - val) <= max(tol, 1) for c in ctrl for n in ncl):
                    matched_won = val
                    matched_evidence = EVIDENCE_E4_IDENTITY
            if matched_won is not None:
                results.append(FieldAudit(field, canon, val, True, None, report_value_won=matched_won,
                                          evidence=matched_evidence))
            elif all(ln.from_gapfill for ln in cands):
                # ★ 갭필(표제기반 실패→detect_sections, 휴리스틱 저신뢰)로만 찾은 표와의 불일치는
                # reader 표선택 불확실(NAVER류)일 수 있어 **fail 아닌 pending**(GAPFILL_UNVERIFIED).
                # 커버리지 확장은 단조(매칭=pass, 불일치=미검증 유지) → fail=0 보존. 잠재 std 버그는 별도.
                results.append(FieldAudit(field, canon, val, False, "GAPFILL_UNVERIFIED", nw))
            else:
                # ★② mismatch 도 축2 로 계측한다(M1/M2, §4 "fail_detail 의 각 항목에도
                # evidence 키를 추가"). 최근접 후보가 non-gapfill 이면 강한 반증(M1), gapfill 이면
                # 약한 반증(M2). M2_WEAK 는 Phase 4-A' 에서 fail_a 승격만 막는다(§1-A 부수결함
                # 봉합) — 그 외 등급은 계측 전용. 실측(Phase 2 census)상 M2_WEAK 는 현재 0건.
                ev = EVIDENCE_M2_WEAK if nearest.from_gapfill else EVIDENCE_M1_STRONG
                results.append(FieldAudit(field, canon, val, False, "VALUE_DIFF",
                                          report_value_won=nw, evidence=ev))
    return results
