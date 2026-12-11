"""B4 프로토타입 · 사업의 내용 — 생산능력/생산실적/가동률 본문 테이블 파서.

DART 정기보고서 "II. 사업의 내용" 절 안에서 생산능력/생산실적/가동률을 다루는 소제목을
찾아, 그 다음에 나오는 표를 (원본 그대로의) 2D 그리드로 변환한다.

설계 근거(2026-07-04 실측, 2개사 비교 — 삼성전자 vs S-Oil):
- 이 절은 XBRL 태깅 대상이 아니라 순수 HTML형 마크업(TABLE/TR/TD, DART 자체 DTD 속성
  ACLASS/AFIXTABLE 등)이라 fin2/extract/xbrl.py 의 ACODE 기반 추출과는 무관하다.
- 헤더가 ROWSPAN/COLSPAN 으로 병합돼 있다(부문·품목은 세로 병합, 기간은 가로 병합 후
  하위행에 세부 열이 다시 나뉨) → 표준 HTML 그리드 확장 알고리즘 필요
  (parser/xml/table_extractor.py 의 계정과목 전용 추출기는 3-열 금액 표 전제라 이 표
  형태엔 안 맞음 — 여기선 범용 그리드 추출기를 새로 둠).
- **회사마다 소제목 형태가 전혀 다름**(예상보다 훨씬 이질적 — 산업별 표본 확대 전 이미
  확인): 삼성전자는 SPAN "(생산능력)"/"(생산실적)"/"(가동률)" 개별 소제목 3개로 분리.
  S-Oil 은 P 순번소제목 "다. 생산능력" / "라. 생산실적 및 가동률"(두 지표를 한 절에
  결합, 표 하나에 생산실적+가동률 열이 같이 있음) → 매처는 길이+키워드 느슨 매칭으로
  양쪽 다 잡고, 결합된 경우 metric="output+utilization" 처럼 표기해 무손실 보존한다.
  다음 절 경계도 우리 키워드가 없는 일반 순번소제목("마. 생산설비의 현황")으로도 인식
  (안 하면 무관한 표까지 딸려 들어옴 — S-Oil 실측으로 확인 후 추가).
- 이 모듈은 "표를 그대로 grid 로 복원"까지만 하고, 캐노니컬 지표명·컬럼 매핑은 하지
  않는다(무손실 우선, fin2 Track B 텍스트 추출기와 동일 철학). B4b 단계에서 더 많은
  산업 표본을 모아 컬럼 해석 규칙을 반복 보강한다.

usage(프로토타입 검증):
    from fin2.extract.biz_section import parse_biz_tables
    rows = parse_biz_tables(Path("raw_report/.../20250311001085.xml"), "00126380", 2024)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from lxml import etree

_MARKERS = {
    "capacity": "생산능력",
    "output": "생산실적",
    "utilization": "가동률",
}
_CELL_TAGS = ("TD", "TH", "TE", "TU")

# DART 사업보고서의 "가./나./다..." 순번 소제목 패턴 — 우리 키워드가 없어도 "다음 절로
# 넘어갔다"는 경계 신호로 쓴다(S-Oil 실측: "마. 생산설비의 현황"이 뒤에 바로 이어져
# 무관한 표(토지·공장 장부가액)까지 딸려 들어오는 걸 방지).
_NUMBERED_HEADING_RE = re.compile(r"^[가-힣]\s*\.\s*\S")


@dataclass
class BizTable:
    metric: str                 # capacity/output/utilization
    narrative: str               # 서브섹션 헤더 다음 문단(있으면) — 단위/산출기준 설명
    grid: list[list[str]]        # rowspan/colspan 확장된 2D 텍스트 그리드(헤더 포함)


# R287-b: DART XML is well-formed, so a real tag with attributes always has a value ("=") in it.
# A "<" + name + whitespace + words + ">" without any "=" is body text in angle brackets
# (`<A 우선주>`, `<The Big Door Prize>`). sanitize_dart_xml (shared with the statement and note
# readers) keeps it, because the name is on its tag whitelist ("A" is the anchor tag), and the
# first parse error then puts libxml2 in recover mode for the whole document, which drops every
# later `&amp;`. Only this reader escapes them; the shared sanitizer is left untouched on purpose.
# R287-c: a name followed directly by "(" or "," (`<MPN(가제)>`) is body text too - no DART tag
# name is followed by those characters.
_ATTRIBUTELESS_TAG = re.compile(
    rb"<(?=[A-Za-z][\w-]*(?:\s+[^<>=\"']*[\w\x80-\xff]|[\x80-\xff]|[(,][^<>=\"']*)[^<>=\"']*>)")


def _escape_attributeless_tags(raw: bytes) -> bytes:
    return _ATTRIBUTELESS_TAG.sub(b"&lt;", raw)


# ★R367 / R366-b (2026-11-21) — biz-reader pre-pass on the raw XML, before the shared sanitizer.
# R367: a <TR> whose value cell stacks one value per item (lines split by `&cr;`, `</P><P>` or
#   `<BR>`, every line a number or a dash) keeps the line breaks of **every** cell as a newline
#   character, so the label cell keeps its items (`알루미늄폼(임대)&cr;판넬폼(갱폼)`) and values the
#   R246 rule cannot split (`728&cr;2,397`) are split too. Other rows keep R224 (break deleted).
# R366-b: a raw newline inside a value-only cell is printed whitespace (the viewer shows a space),
#   not a line break (`1⏎55`, `-⏎15.71`); it becomes one space so it is never read as a stack.
# Only the biz readers use this loader (order/production/sales/catalog); report_lines untouched.
_R367_PREPASS = True
_PP_TR = re.compile(r"<TR\b[^>]*>.*?</TR>", re.S | re.I)
_PP_TD = re.compile(r"(<T[DHE]\b[^>]*>)(.*?)(</T[DHE]>)", re.S | re.I)
_PP_BREAK = re.compile(r"&cr;|</P\s*>\s*<P\b[^>]*>|<BR\s*/?>", re.I)
_PP_TAG = re.compile(r"<[^>]+>")
_PP_NUM_LINE = re.compile(r"^[△−-]?\(?-?\d[\d,]*(?:\.\d+)?\)?%?$")
_PP_DASHES = frozenset(("-", "－", "—", "―", "─"))
_PP_VALUE_ONLY = re.compile(r"^[\s\d,.()%△−\-－—―─]*\d[\s\d,.()%△−\-－—―─]*$")


def _pp_lines(content: str) -> list[str]:
    t = _PP_TAG.sub("", _PP_BREAK.sub("\x00", content))
    return [re.sub(r"\s+", "", x) for x in t.split("\x00") if x.strip()]


_PP_DATE_LINE = re.compile(r"^(?:19|20)\d{2}(?:[.\-/]\d{1,2}){0,2}\.?$")


def _pp_is_stacked(content: str) -> bool:
    lines = _pp_lines(content)
    return (len(lines) >= 2 and all(_PP_NUM_LINE.match(x) or x in _PP_DASHES for x in lines)
            and any(_PP_NUM_LINE.match(x) for x in lines)
            and not all(_PP_DATE_LINE.match(x) for x in lines if x not in _PP_DASHES))


def _pp_tr(m: "re.Match") -> str:
    tr = m.group(0)
    if "<TABLE" in tr.upper():
        return tr  # a nested table inside the row: the regex cell split is not reliable there
    if "&cr;" in tr or "<BR" in tr.upper() or "</P" in tr.upper():
        if any(_pp_is_stacked(td.group(2)) for td in _PP_TD.finditer(tr)):
            tr = _PP_TD.sub(lambda t: t.group(1) + _PP_BREAK.sub("&#10;", t.group(2)) + t.group(3), tr)
    if "\n" in tr:
        def _space(t: "re.Match") -> str:
            body = t.group(2)
            if "\n" not in body:
                return t.group(0)
            plain = _PP_TAG.sub("", body).replace("&cr;", "").replace("&#10;", "")
            if not _PP_VALUE_ONLY.match(plain):
                return t.group(0)
            return t.group(1) + re.sub(r"[ \t]*\r?\n\s*", " ", body) + t.group(3)
        tr = _PP_TD.sub(_space, tr)
    return tr


def biz_raw_prepass(raw: bytes) -> bytes:
    """R367 + R366-b pre-pass (see above). `raw` is UTF-8 here; undecodable bytes round-trip."""
    if not _R367_PREPASS:
        return raw
    text = raw.decode("utf-8", "surrogateescape")
    return _PP_TR.sub(_pp_tr, text).encode("utf-8", "surrogateescape")


def _load_root_uncached(file_path: Path) -> Optional[etree._Element]:
    """XML 루트 로드. 구형 DART 보고서(~2010년대)는 UTF-8 로 선언됐지만 실제 EUC-KR 인 경우가
    많아 인코딩 자동감지 폴백(_detect_xml_encoding 재사용) + 대용량 사업보고서용 huge_tree."""
    from parser.xml.dart_xml_parser import _detect_xml_encoding, sanitize_dart_xml
    from collector.raw_paths import on_disk

    with open(on_disk(file_path), "rb") as f:   # NFC path vs NFD folder on the NAS (2026-11-17)
        raw = f.read()
    parser = etree.XMLParser(recover=True, huge_tree=True)
    if _detect_xml_encoding(raw) != "utf-8":
        # EUC-KR → UTF-8 재인코딩 후 선언 교체(text.py/shares.py 폴백과 동일 전략)
        raw = re.sub(rb'encoding\s*=\s*"[^"]*"', b'encoding="utf-8"',
                     raw.decode("euc-kr", "replace").encode("utf-8"), count=1)
    # R224: 선언 안 된 `&cr;` 등과 이스케이프 안 된 `&`·`<` 를 파싱 전에 복구한다. 이걸 빼먹어
    # 사업의 내용 표의 `H&B사업본부` 가 `H사업본부` 로, `<연구인력현황>` 이 `현황>` 으로 적재됐다
    # (verification scope biz 기계대조 mb1, 2026-10-27).
    raw = sanitize_dart_xml(_escape_attributeless_tags(biz_raw_prepass(raw)))
    try:
        return etree.fromstring(raw, parser)
    except Exception:
        try:
            return etree.fromstring(
                raw, etree.XMLParser(recover=True, huge_tree=True, encoding="utf-8"))
        except Exception:
            return None


_ROOT_CACHE: dict = {"key": None, "root": None}


def _load_root(file_path: Path) -> Optional[etree._Element]:
    """`_load_root_uncached` with a one-entry cache: one filing is read 2-3 times in a row (biz
    tables, sales/catalog, order backlog in fin2/layer2/biz_raw_tables.py) and the parse is the
    cost (sanitize_dart_xml is most of it). Safe because no reader mutates the tree (checked
    2026-10-28). Keyed by path + mtime + size, so a rewritten file is read again."""
    try:
        st = Path(file_path).stat()
        key = (str(file_path), st.st_mtime_ns, st.st_size)
    except OSError:
        return _load_root_uncached(file_path)
    if _ROOT_CACHE["key"] != key:
        _ROOT_CACHE["root"] = _load_root_uncached(file_path)
        _ROOT_CACHE["key"] = key
    return _ROOT_CACHE["root"]


def _tag(el) -> str:
    return el.tag.upper() if isinstance(el.tag, str) else ""


def _text(el) -> str:
    return "".join(el.itertext()).strip()


def _direct_trs(table_elem: etree._Element) -> list[etree._Element]:
    """table_elem 소속 TR 만(중첩 TABLE 안의 TR 제외). DART 문서는 때때로 페이지 레이아웃용
    바깥 TABLE 이 실제 표(들)를 통째로 감싼다 — `.//TR` 은 그 중첩 표들의 TR 까지 전부 형제
    행처럼 끌어와 거대 오염 grid 를 만든다(실측 2026-07-05: LG 2011 사업보고서, 중첩 TABLE
    859개, 최대 TABLE 3073 TR 중 3069개=99.9%가 중첩분 — 법인세비용 등 재무제표 라인이
    생산표로 오염). 중첩된 실제 표는 root.iter() 가 별도 TABLE element 로 이미 캡처하므로
    이 필터링으로 데이터 손실은 없다(바깥 래퍼는 대개 거의 빈 grid 가 되어 자연 배제됨)."""
    out = []
    for tr in table_elem.iter("TR"):
        anc = tr.getparent()
        nested = False
        while anc is not None and anc is not table_elem:
            if _tag(anc) == "TABLE":
                nested = True
                break
            anc = anc.getparent()
        if not nested:
            out.append(tr)
    return out


def expand_table_grid(table_elem: etree._Element) -> list[list[str]]:
    """
    TABLE 요소를 ROWSPAN/COLSPAN 반영한 완전한 2D 텍스트 그리드로 변환(표준 HTML 확장
    알고리즘). 병합 셀은 값이 각 점유 칸에 복제된다(관용적 표현 — 합계 이중집계 방지는
    소비자 책임, 원본 형태를 그대로 보존하는 게 이 레이어의 목적).
    """
    trs = _direct_trs(table_elem)
    grid: list[list[Optional[str]]] = []
    # row_idx -> col_idx -> value, 미리 계산한 rowspan 점유를 기록해두는 용도
    pending: dict[int, dict[int, str]] = {}

    for r, tr in enumerate(trs):
        if r not in pending:
            pending[r] = {}
        row: list[Optional[str]] = []
        col = 0

        def _next_free_col(c: int) -> int:
            while c in pending[r]:
                row_extend(c)
                c += 1
            return c

        def row_extend(upto: int) -> None:
            while len(row) <= upto:
                row.append(None)

        # 이 행에 이전 rowspan 으로 예약된 값부터 채움
        for c, v in sorted(pending.get(r, {}).items()):
            row_extend(c)
            row[c] = v

        for child in tr:
            if _tag(child) not in _CELL_TAGS:
                continue
            col = _next_free_col(col)
            row_extend(col)
            text = _text(child)
            colspan = int(child.get("COLSPAN") or child.get("colspan") or 1)
            rowspan = int(child.get("ROWSPAN") or child.get("rowspan") or 1)
            for dc in range(colspan):
                row_extend(col + dc)
                row[col + dc] = text
                if rowspan > 1:
                    for dr in range(1, rowspan):
                        pending.setdefault(r + dr, {})[col + dc] = text
            col += colspan

        grid.append(["" if v is None else v for v in row])

    return grid


_HEADING_MAX_LEN = 40   # 소제목 후보 최대 길이(내러티브 본문과 구별 — 실측: 삼성 15자, S-Oil 12자)
_HEAD_WINDOW = 50       # 본문 융합형 소제목에서 앞머리 관찰 폭
# 넘버링 접두((2)·2)·나.·2.·①·ⅰ 등) 뒤 생산 키워드로 '시작'하는 문단 = 본문에 소제목이 붙은 경우.
# 실측(2026-07-04): 흥국 "(2) 생산능력, 생산실적, 가동률연결기업의…", 에이텍 "2) 생산실적 및 가동률당기말…"
# 처럼 소제목과 본문이 한 <P>에 융합돼 길이 40자 필터에 걸리던 케이스를 회수한다.
_HEADING_PREFIX_RE = re.compile(
    r"^\s*(?:[\(（]?\s*\d+\s*[\)）.]|\d+\s*[.)]|[가-힣]\s*[.)]|[①-⑳㉠-㉿]|[ⅰ-ⅹ]+\s*[.)]?)?\s*"
    r"(?:생산\s*능력|생산\s*실적|가동\s*[률율])")


def _heading_metrics(text: str) -> list[str]:
    """소제목 텍스트에서 매칭되는 지표 키(들)를 반환. 헤딩 아니면 빈 리스트.
    실측(2026-07-04) 발견: 회사마다 표기가 전혀 다름 —
      삼성전자: SPAN "(생산능력)"/"(생산실적)"/"(가동률)" 개별 소제목.
      S-Oil:    P "다. 생산능력" / "라. 생산실적 및 가동률"(두 지표 한 절에 결합).
      흥국/에이텍: 소제목이 본문과 한 <P>에 융합("(2) 생산능력, 생산실적, 가동률…") → 앞머리 판정.
    (a) 짧은 순수 소제목: 길이≤40 + 키워드 포함. (b) 융합형: 넘버링+생산키워드로 시작하면 앞머리
    _HEAD_WINDOW 안의 키워드를 지표로 채택(뒤 표는 B4b 생산열/깨끗수치 필터가 보호)."""
    t = text.strip().replace("가동율", "가동률")   # 율/률 표기 변이 정규화(실측: 아세아텍 '가동율')
    if not t:
        return []
    if len(t) <= _HEADING_MAX_LEN:
        return [key for key, kw in _MARKERS.items() if kw in t]
    if _HEADING_PREFIX_RE.match(t):
        head = t[:_HEAD_WINDOW]
        return [key for key, kw in _MARKERS.items() if kw in head]
    return []


_METRIC_LABEL_MAX_LEN = 10   # 전치형 지표열 값 순수라벨 상한(생산능력/생산실적/가동률=4~5자)


def _pure_metric_label(text: str) -> list[str]:
    """차원열 값이 '그 자체로' 순수 지표명인지(전치형 레이아웃 지표열 승격 전용, 아세아텍류
    '구분' 열 값 = "생산능력"/"생산실적"/"가동율"). _heading_metrics 는 소제목 탐지용이라
    40자까지 허용 → 짧은 각주/비고 문장(예: "※ 조립LINE 기준 가동율(각 공장별 SHIFT운영
    반영)", 34자)까지 지표라벨로 오인해 해당 열 전체를 전치형으로 잘못 승격시킨다(실측:
    현대위아 2006, 비고열의 각주 1건이 60% 문턱을 채워 가동가능시간/실제가동시간 수치까지
    가동률(%)로 오염). 진짜 라벨은 훨씬 짧으므로 상한을 대폭 낮춘다."""
    # 원문은 자간을 공백으로 벌려 쓰는 일이 흔하다("가 동 율", "생 산 실 적"). 공백을 남겨두면
    # 키워드 매칭이 실패해 **전치형 지표열 승격이 무산되고, 모든 행이 표 metric 폴백(capacity)
    # 으로 뭉개진다**(실측 엠플러스: '생산실적' 행이 capacity 로 적재됨). 공백 제거 후 매칭한다.
    # 길이 상한은 공백 제거 뒤에도 그대로 적용돼 각주 문장이 라벨로 오인될 여지는 없다.
    t = re.sub(r"\s+", "", text).replace("가동율", "가동률")
    if not t or len(t) > _METRIC_LABEL_MAX_LEN:
        return []
    return [key for key, kw in _MARKERS.items() if kw in t]


def find_biz_subsections(root: etree._Element, max_tables_per_marker: int = 3) -> list[BizTable]:
    """
    생산능력/생산실적/가동률 소제목(P 또는 SPAN, 회사마다 형태가 다름 — _heading_metrics 참조)을
    문서 순서로 찾아, 각 소제목 다음(다음 소제목 전까지, 최대 max_tables_per_marker 개) TABLE 을
    grid 로 변환해 반환. 한 소제목이 여러 지표를 겸하면(S-Oil "생산실적 및 가동률") metric 을
    "output+utilization" 처럼 결합 표기해 무손실 보존한다.
    """
    elements = list(root.iter())
    marker_positions: list[tuple[int, str]] = []
    for i, el in enumerate(elements):
        if _tag(el) not in ("SPAN", "P"):
            continue
        hits = _heading_metrics(_text(el))
        if hits:
            marker_positions.append((i, "+".join(hits)))

    results: list[BizTable] = []
    for idx, (pos, metric) in enumerate(marker_positions):
        next_pos = marker_positions[idx + 1][0] if idx + 1 < len(marker_positions) else len(elements)

        # 우리 키워드가 없는 순번 소제목("마. 생산설비의 현황" 등)을 만나면 거기서 창을
        # 잘라낸다 — 다음 절로 넘어갔다는 뜻이라, 그 이후 표는 무관할 가능성이 높음(S-Oil 실측).
        for j in range(pos + 1, next_pos):
            t = _text(elements[j])
            if (_tag(elements[j]) in ("SPAN", "P") and len(t) <= _HEADING_MAX_LEN
                    and _NUMBERED_HEADING_RE.match(t) and not _heading_metrics(t)):
                next_pos = j
                break

        window = elements[pos:next_pos]

        narrative_parts = []
        tables: list[etree._Element] = []
        seen_table_ids = set()
        for el in window:
            if _tag(el) in ("SPAN", "P") and el is not window[0]:
                t = _text(el)
                if t and not _heading_metrics(t):
                    narrative_parts.append(t)
            if _tag(el) == "TABLE" and id(el) not in seen_table_ids:
                seen_table_ids.add(id(el))
                tables.append(el)
                if len(tables) >= max_tables_per_marker:
                    break

        # 첫 표가 "(단위: ...)" 만 있는 1x1 표인 경우가 흔함(삼성전자 실측) — narrative 에 흡수.
        data_tables = []
        for t in tables:
            grid = expand_table_grid(t)
            if len(grid) <= 1 and len(grid[0]) <= 1 if grid else True:
                if grid and grid[0]:
                    narrative_parts.append(grid[0][0])
                continue
            data_tables.append(grid)

        for grid in data_tables:
            results.append(BizTable(metric=metric, narrative=" ".join(narrative_parts), grid=grid))

    return results


def parse_biz_tables(file_path: Path, corp_code: str, fiscal_year: int) -> list[dict]:
    """
    최상위 진입점(프로토타입) — 파일 하나에서 생산능력/생산실적/가동률 표를 찾아
    (corp_code, fiscal_year, metric, narrative, grid) 딕셔너리 리스트로 반환.
    grid 는 원본 그대로(정규화 없음) — 캐노니컬 스키마 매핑은 B4b 이후.
    """
    root = _load_root(file_path)
    if root is None:
        return []
    tables = find_biz_subsections(root)
    return [
        {
            "corp_code": corp_code,
            "fiscal_year": fiscal_year,
            "metric": t.metric,
            "narrative": t.narrative,
            "grid": t.grid,
        }
        for t in tables
    ]


# ─────────────────────────────────────────────────────────────────────────────
# B4a · 캐노니컬 매핑 — 무손실 grid 를 long-format 지표행으로 해석
# ─────────────────────────────────────────────────────────────────────────────
# 실측 3사(삼성전자·S-Oil·HD현대중공업)로 확인한 표 형태:
#   - 좌측 차원열(부문/품목/구분/단위) + 우측 값열(기간 또는 지표 세부)
#   - 헤더가 1~2행: 상단=기간(제N기/YYYY년), 하단=세부지표(생산능력/생산실적/가동률)
#   - 값열이 기간별(삼성 capacity/output)일 수도, 지표세부별(삼성 utilization: 능력/실적/가동률
#     한 표에 병렬)일 수도, 둘의 교차(S-Oil output+utilization)일 수도 있음.
#   - 기간 미검출 보조표(S-Oil 표준생산능력/가동가능일수)는 period_year=NULL + 컬럼헤더를
#     period_label 로 보존해 무손실.

_METRIC_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("utilization", ("가동률", "가동율")),
    ("output",      ("생산실적", "실제 생산", "실제생산", "생산량")),
    ("capacity",    ("생산능력", "표준생산능력", "생산 능력")),
]
_UNIT_HEADER_KW = ("단위",)
# 값열이 '생산 데이터 열'인지 판정하는 도메인 키워드 — 기간(제N기/연도)도 없고 이 키워드도
# 없는 값열은 생산표가 아니라 유형자산 장부금액·공장 소재지/면적 등(PP&E/facility) 표라
# 판단해 버린다. 실측(2026-07-04): 01435489 감가상각표·00120076 면적/가액표 오포착 방지.
_PRODUCTION_COL_KW = ("생산", "가동", "능력", "설비")
# 매출(판매)표 판별 키워드 — 융합형 소제목 탐지가 생산문단 뒤의 매출실적표(제N기 기간열·
# 백만원)를 잘못 잡는 것을 차단. 부문/품목 라벨의 과반이 이 단어를 담으면 매출표로 보고 버린다.
# ('수출액/내수액'은 '수출ATM/내수ATM' 같은 정상 생산품목과 구별하려 '액'까지 요구).
_SALES_KW = ("매출", "판매", "수출액", "내수액")
# 원재료 매입처 현황표 판별 키워드 — 생산문단(예: "3) 생산설비 현황") 뒤에 이어지는 주요
# 매입원재료표(사업부문/매입유형/품목/주요매입처/공급의안정성 등, 값열="수량 (비중%)")를
# 생산데이터로 오포착하는 것을 차단(실측 2026-07-05: GS 2023, 화력발전 원재료 유연탄
# 529,580(비중67.3%)를 가동률 67.3%대신 부풀린 숫자로 오염). 헤더에 이 단어들이 있으면
# 매입표로 보고 버린다(HD현대중공업 "주요 원재료 및 생산능력" 유사 케이스와 동일 계열).
_PURCHASE_HEADER_KW = ("매입처", "매입유형", "공급의안정성", "매입처와의")
# 손익계산서/재무상태표 라인항목 키워드 — 생산문단 뒤에 부문별 재무요약표(매출액/순이익/
# 총자산/부채)가 이어지는 경우를 차단(실측 2026-07-05: SG세계물산 2017, 부문별 "순이익(손실)"
# %증감이 utilization 으로 오염 -16.6%~-106.1%). 이 단어들은 생산표에 나올 일이 없어
# 데이터행(라벨)에 단 1건만 있어도 표 전체를 재무표로 판단해 버린다(과반 문턱 불필요).
_FINANCIAL_STMT_KW = (
    "총자산", "부채", "순이익", "당기순", "매출총이익", "영업이익", "자기자본",
    # 유형자산 취득원가/감가상각누계액 롤포워드표 — "제N기" 기간헤더를 갖고 있어 생산열 필터를
    # 통과해버림(실측: 현대힘스 2025, 기초/취득/처분/감가상각/기말/취득원가 표가 "2028년(제18기)"
    # 표기와 함께 capacity 로 오염 — 참고로 이 "2028년" 자체도 원본 공시 오기: 제17기=2024 인데
    # 제18기가 2025 아닌 2028 로 잘못 표기된 소스 데이터 이슈, 파서 버그 아님).
    "취득원가", "감가상각누계액",
    # 특수관계자 약정 공시("약정 금액"/"약정에 대한 설명") — 생산과 무관(실측: 롯데에너지머티리얼즈).
    "약정 금액", "약정에 대한",
)
_PERIOD_GI_RE = re.compile(r"제\s*(\d+)\s*기")
# 자릿수 경계 가드(?<!\d)/(?!\d) 필수 — 없으면 큰 숫자·소수 내부에 우연히 낀 4자리를 연도로
# 오인한다(실측: SUN&L 2023 '0.0119072CBM'의 "1907" 부분매치 → period_year=1907 오염).
_PERIOD_YEAR_RE = re.compile(r"(?<!\d)(19|20)\d{2}(?!\d)")
_NUM_LEAD_RE = re.compile(r"^\(?\s*-?[\d,]+(?:\.\d+)?")


@dataclass
class BizMetricRow:
    metric: str
    segment: Optional[str]
    item: Optional[str]
    period_label: Optional[str]
    period_year: Optional[int]
    value: float
    unit: Optional[str]
    is_ratio: bool


def _looks_numeric(s: str) -> bool:
    """셀이 수치값(콤마·소수·%·괄호음수·후행단위 허용)인지."""
    t = s.strip()
    if not t:
        return False
    return bool(_NUM_LEAD_RE.match(t)) and any(c.isdigit() for c in t)


def _is_clean_number(s: str) -> bool:
    """'깨끗한 수치 셀'(값열 판정용) — 선두 숫자 + 짧은 후행단위만. 계산식·서술형(÷×=,
    '2,350시간 ÷2,760시간×100=85.1%' 같은 계산근거 컬럼)은 값열이 아니라 배제한다."""
    t = s.strip()
    if not t or not _looks_numeric(t):
        return False
    if any(ch in t for ch in ("÷", "×", "=", "/")):
        return False
    # R367: a stacked value cell (one number per item line) is a value cell too — unless every
    # line looks like a year (a stacked period header such as "2023\n2024")
    if "\n" in t and _R367_EXPAND and is_stacked_amount_cell(t):
        return not all(_YEAR_LINE_RE.match(x.strip()) for x in t.split("\n") if x.strip())
    tail = t[_NUM_LEAD_RE.match(t).end():].strip().lstrip("%").strip()
    return len(tail) <= 6


_YEAR_LINE_RE = re.compile(r"^(?:19|20)\d{2}$")
_DATE_LINE_RE = re.compile(r"^(?:19|20)\d{2}(?:[.\-/]\d{1,2}){0,2}\.?$")


# 기간을 나타내는 헤더 셀 — 연도 단독("2023"/"2025년"), 추정("2025(E)"), 기수("제34기").
# _is_clean_number 는 이런 셀도 '수치'로 보기 때문에, 헤더/데이터 경계를 잡을 때 이걸로 걸러야
# 한다. 안 그러면 **연도만 적힌 헤더 첫 행이 데이터행으로 판정돼 표 전체가 버려진다.**
#   ★ '년도' 와 '연도' 를 모두 받아야 한다(두음법칙 표기 흔들림). '연도' 를 빼면
#     '2024연도' 헤더가 데이터로 오판돼 그 표가 통째로 버려진다(실측 나무에이엑스 0행 원인).
_PERIOD_HEADER_RE = re.compile(
    r"^[\(（\[]?\s*(?:19|20)\d{2}\s*(?:년도|연도|년|연)?\s*"
    r"(?:[\(（]?\s*(?:E|F|P|추정|예상|계획)\s*[\)）]?)?\s*[\)）\]]?$")


def _is_period_header_cell(s: str) -> bool:
    t = re.sub(r"\s+", "", s or "")
    if not t:
        return False
    if _PERIOD_GI_RE.search(t):
        return True
    return bool(_PERIOD_HEADER_RE.match(t))


# ── 병합열 셀 판정 ──────────────────────────────────────────────────────────
# 제출사가 열 전체를 셀 하나에 몰아넣은 표가 있다(실측 일양약품 20260318000595 지적재산권
# 보유현황: <TD HEIGHT="1794"> 안에 44개 연도가 구분자 없이 이어붙음). DART 웹은 고정폭
# 줄바꿈으로 정상처럼 보이지만 **행 구조가 문서에 기록돼 있지 않다** — 그 표의 열별 항목 수가
# 44/68/56 으로 서로 맞지 않아 짝을 지을 방법이 없다(추측 금지 = R6).
# 이런 셀을 그대로 파싱하면 44개 연도가 이어붙은 2.025e+175 같은 **날조된 값**이 나온다.
_YEAR_RUN_RE = re.compile(r"(?:(?:19|20)\d{2}){4,}")   # 4자리 연도가 4개 이상 연속
_NUM_TOKEN_RE = re.compile(r"[\d,]{3,}")

# 한 값이 가질 수 있는 최대 자릿수. 원 단위로 봐도 대형 은행 파생 명목금액이 1e15(16자리)
# 수준이고, 19자리(=100경원)짜리 공시 값은 존재하지 않는다. 그래서 19자리 이상은 '큰 값'이
# 아니라 **여러 값이 이어붙은 것**으로 확정할 수 있다. 크기가 아니라 자릿수로 보는 이유는
# 콤마가 섞인 병합("500,0001,302,500")도 같이 잡기 위함이다.
_MAX_PLAUSIBLE_DIGITS = 19


def merged_cell_reason(cell: str) -> Optional[str]:
    """셀이 '여러 값이 병합된 것'으로 확정되면 사유를, 아니면 None.

    값의 **크기**가 아니라 **자릿수·구조**로 판정한다 — 파생상품 명목금액처럼 실제로 조 단위인
    값(다올투자증권 9.88조 = 13자리)을 잘못 버리지 않기 위함이다.
    """
    t = (cell or "").strip()
    if not t:
        return None
    if _YEAR_RUN_RE.search(t.replace(" ", "")):
        return "연도 4개+ 연속"
    for tok in _NUM_TOKEN_RE.findall(t.replace(" ", "")):
        if len(tok.replace(",", "")) >= _MAX_PLAUSIBLE_DIGITS:
            return f"단일 값 불가 자릿수({len(tok.replace(',', ''))}자리)"
    return None


def is_merged_column_table(grid: list[list[str]]) -> Optional[str]:
    """표 안에 병합열 셀이 하나라도 있으면 사유. 그 표는 값을 만들지 않는다."""
    for row in grid or []:
        for cell in row:
            why = merged_cell_reason(cell)
            if why:
                return why
    return None


# R363 (shared since R366): a grouped number wrapped inside the cell ("1,\n918", "(18,3\n99)") is
# one printed number. Joined only when the whitespace-free text is exactly a thousands-grouped
# number and the text before the break is not, so two complete numbers are never joined.
_GROUPED_NUM_RE = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})+\)?$")
_PLAIN_NUM_RE = re.compile(r"^\(?-?\d+(?:\.\d+)?\)?%?$")


def join_wrapped_number(cell: str) -> str:
    t = (cell or "").strip()
    if not re.search(r"[\d,(\-]\s+[\d,)]", t):
        return cell
    joined = re.sub(r"\s+", "", t)
    parts = re.split(r"\s+", t)
    if _GROUPED_NUM_RE.match(joined) and not _GROUPED_NUM_RE.match(parts[0]):
        return joined
    # R366-b: a plain number wrapped by printed whitespace ("1 55", "- 15.71"); never two
    # complete grouped numbers ("1,000 2,000")
    if (_R367_EXPAND and "\n" not in t and _PLAIN_NUM_RE.match(joined)
            and sum(1 for x in parts if _GROUPED_NUM_RE.match(x)) < 2):
        return joined
    return cell


_R366_STACKED_ROWS = True
_STACK_DASHES = frozenset(("-", "－", "—", "―", "─"))
_STACK_LINE_RE = re.compile(r"^[△−-]?\(?-?\d[\d,]*(?:\.\d+)?\)?%?$")


def is_stacked_amount_cell(cell: str) -> bool:
    """R366: one cell printing one value per line for several items (DART `&cr;`, kept as a line
    break by R246) — 금강공업 FY2015 생산 `167,334\n23,018` under a label naming both items.
    _parse_value would read the first line under that combined label, so the mappers make no row
    from it (R6: the lines cannot be paired with items). Two lines whose second is in brackets
    (`102,759,182\n(72,210)`, amount + foreign-currency or cumulative note) are not a stack."""
    if not _R366_STACKED_ROWS:
        return False
    cell = join_wrapped_number(cell)
    lines = [ln.strip() for ln in (cell or "").split("\n") if ln.strip()]
    # a dash line is the empty value of one stacked item ("14,884\n-\n14,884" = 내수 | 수출 | 계)
    if (len(lines) < 2 or not all(_STACK_LINE_RE.match(ln) or ln in _STACK_DASHES for ln in lines)
            or not any(_STACK_LINE_RE.match(ln) for ln in lines)):
        return False
    # stacked dates or years ("1993.12\n1993.09", "2023\n2024") are not amounts
    if all(_DATE_LINE_RE.match(ln) for ln in lines if ln not in _STACK_DASHES):
        return False
    return not (len(lines) == 2 and lines[1].startswith("(") and lines[1].endswith(")"))


# ★R367 (2026-11-21, user decision: recommended scope) — a stacked row (R366) becomes one row per
# item when exactly one label cell prints as many lines as the stacked value cells (n); the other
# label cells are a shared label (their lines joined as R224 did), every other cell with n lines is
# split by line (dates, units per item), stacked values give line i. Otherwise no row (R366): two
# n-line label cells cannot be told from one label wrapped over lines; a one-line number beside the
# stack belongs to no item. Rows with a stacked cell keep R224 labels when they are not expanded.
_R367_EXPAND = True


def _cell_lines(cell: str) -> list[str]:
    return [x.strip() for x in join_wrapped_number(cell or "").split("\n") if x.strip()]


def expand_stacked_rows(rows: list[list[str]], label_cols, val_cols) -> list[list[str]]:
    label_set = {c for c in label_cols if c is not None}
    val_cols = [c for c in val_cols if c is not None]
    out: list[list[str]] = []
    for row in rows:
        stacked = [c for c in val_cols if c < len(row) and is_stacked_amount_cell(row[c])]
        any_stack = stacked or any(is_stacked_amount_cell(v) for v in row)
        if not any_stack:
            out.append(row)
            continue
        if not stacked or not _R367_EXPAND:
            # stacked cell outside the value columns, or expansion off: R224 labels, R366 decides
            out.append([v.replace("\n", "") if c in label_set else v for c, v in enumerate(row)])
            continue
        ns = {len(_cell_lines(row[c])) for c in stacked}
        if len(ns) != 1:
            continue
        n = ns.pop()
        if any((row[c] or "").strip() not in ("",) + tuple(_STACK_DASHES)
               for c in val_cols if c < len(row) and c not in stacked):
            continue
        n_labels = [c for c in label_set if c < len(row) and len(_cell_lines(row[c])) == n]
        if len(n_labels) != 1:
            continue
        for i in range(n):
            new = []
            for c, v in enumerate(row):
                ls = _cell_lines(v)
                if len(ls) == n:
                    new.append(ls[i])
                elif c in label_set:
                    new.append("".join(ls))
                else:
                    new.append(v)
            out.append(new)
    return out


def _parse_value(s: str) -> tuple[Optional[float], bool, Optional[str]]:
    """셀 → (숫자값, 비율여부, 인라인단위). 파싱 실패 시 (None, ..)."""
    t = s.strip()
    if not t or t in ("-", "－", "—", "N/A", "해당없음"):
        return None, False, None
    # DART 표의 음수 표기 '△'(및 유니코드 마이너스) — _NUM_LEAD_RE 는 선두가 숫자/괄호/ASCII
    # 하이픈일 때만 매치하므로 이 셀들은 통째로 **버려진다**(실측 삼성전자 2024 주요제품 매출
    # '기타 △285,155'가 유실). 희소하지만(카탈로그 대상 표 400사 중 1사 6셀) 조용한 손실이라
    # 여기서 부호로 정규화한다. '▲/▼'는 증감 표시로도 쓰여 의미가 확정되지 않으므로 건드리지 않는다.
    tri_neg = False
    if t[0] in ("△", "▽", "−"):
        tri_neg = True
        t = t[1:].lstrip()
    m = _NUM_LEAD_RE.match(t)
    if not m:
        return None, False, None
    raw = m.group(0)
    if not any(ch.isdigit() for ch in raw):
        # "," 단독처럼 [\d,]+ 가 콤마만 매치한 빈 셀(실측: 00129280 2005 구형 표) — 숫자 아님.
        return None, False, None
    neg = raw.lstrip().startswith("(") and t.rstrip().endswith(")")
    # 비율여부 = 매칭된 숫자 바로 뒤에 % 가 오는지(문자열 아무데나 % 가 있으면 오판 —
    # 실측 GS 2023 "194,013 (24.7%)": 추출값은 194,013 인데 뒤 괄호비중 % 때문에 비율로
    # 오분류될 뻔함. 매칭 직후로 한정해야 안전).
    tail_full = t[m.end():].strip()
    # 괄호음수 "(703)" 의 닫는 괄호가 남으면 아래 inline_unit 로직이 그것을 **단위 ')'** 로
    # 읽어 버린다(실측 한솔홈데코 부문별 영업이익 -703 의 unit=')'). 부호로 이미 해석했으니 뗀다.
    if neg and tail_full.endswith(")"):
        tail_full = tail_full[:-1].strip()
    is_ratio = tail_full.startswith("%")
    # 콤마-소수점 오기 보정(퍼센트 셀 한정) — 마침표 없이 콤마 뒤 1~2자리만 있으면 그 콤마를
    # 소수점으로 재해석(실측: 네오티스 "84,38%"→8438%, 위더스제약 "43,94%"→4394% 버그).
    if is_ratio and "." not in raw:
        ci = raw.rfind(",")
        if ci != -1:
            frac = raw[ci + 1:]
            if 1 <= len(frac) <= 2 and frac.isdigit():
                raw = raw[:ci] + "." + frac
    num = float(raw.replace("(", "").replace(",", "").strip())
    if neg or tri_neg:
        num = -num
    # 후행 인라인 단위(예: "362.2일", "8,692시간") — 남은 텍스트에 숫자 없고 %가 아니면 단위로.
    tail = tail_full.lstrip("%").strip()
    inline_unit = tail if (tail and not any(c.isdigit() for c in tail) and len(tail) <= 8) else None
    return num, is_ratio, inline_unit


def _narrative_unit(narrative: str) -> Optional[str]:
    """'(단위 : 천배럴)' 처럼 단일 단위만 있으면 추출(혼합이면 None — 행별 단위열/인라인 우선)."""
    m = re.search(r"단위\s*[:：]\s*([^)\]]+)", narrative or "")
    if not m:
        return None
    u = m.group(1).strip()
    # 혼합 단위(콤마/및 로 나열)면 신뢰 불가 → None.
    if "," in u or "및" in u or len(u) > 10:
        return None
    return u or None


def map_biz_table(bt: BizTable, fiscal_year: int) -> list[BizMetricRow]:
    """무손실 grid → 구조화된 지표행. 해석 불가 컬럼은 period_label 로 헤더를 보존(무손실)."""
    grid = [list(r) for r in bt.grid if r]
    if len(grid) < 2:
        return []
    # 열 전체가 한 셀에 병합된 표는 값을 만들지 않는다 — 행 구조가 원문에 없어 짝을 지을 수
    # 없고, 그대로 파싱하면 날조된 값이 나온다(사용자 결정 2026-08-01: 이런 표는 일단 건너뛰고
    # 더 나은 방법을 찾은 뒤 보강). 원본 grid 는 biz_section_tables 에 그대로 남는다.
    if is_merged_column_table(grid):
        return []
    ncols = max(len(r) for r in grid)
    grid = [r + [""] * (ncols - len(r)) for r in grid]

    # 1) 헤더행/데이터행 분리 — '깨끗한 수치' 셀이 처음 나오는 행부터 데이터.
    #    _looks_numeric(선두숫자만) 은 헤더의 날짜셀 "2025.06.30(제47기)" 도 수치로 오인해
    #    header_rows 를 비워버림 → _is_clean_number(짧은 후행단위만 허용) 로 판정.
    #    또한 연도만 적힌 헤더행("사업부문|2025년|2025년|2024년")도 _is_clean_number 에는 수치로
    #    보여 first_data=0 이 되고 표가 통째로 버려진다 — 실측(2026-07-31, 250사 표본) 생산표
    #    420개 중 33개(7.9%)가 이 경로로 조용히 유실되고 있었다. 기간 헤더 셀은 제외한다.
    first_data = next((i for i, r in enumerate(grid)
                       if any(_is_clean_number(c) and not _is_period_header_cell(c) for c in r)),
                      None)
    if first_data is None or first_data == 0:
        return []
    header_rows, data_rows = grid[:first_data], grid[first_data:]

    # 2) 열 분류 — 데이터셀의 과반이 '깨끗한 수치'면 값열, 아니면 차원열(계산근거·서술 컬럼 배제).
    dim_cols, val_cols = [], []
    for c in range(ncols):
        col = [data_rows[r][c].strip() for r in range(len(data_rows))]
        nonempty = [v for v in col if v]
        clean = sum(1 for v in nonempty if _is_clean_number(v))
        (val_cols if nonempty and clean >= len(nonempty) / 2 else dim_cols).append(c)
    if not val_cols:
        return []

    # 단위열(헤더에 '단위') 식별 → 라벨열과 분리.
    unit_col = None
    for c in dim_cols:
        head = " ".join(header_rows[r][c] for r in range(len(header_rows)))
        if any(k in head for k in _UNIT_HEADER_KW):
            unit_col = c
            break
    label_cols = [c for c in dim_cols if c != unit_col]

    # 전치형 레이아웃 — 지표명(생산능력/생산실적/가동률)이 열 헤더가 아니라 '구분' 차원열의
    # 값으로 들어간 경우(아세아텍류). 값의 과반이 지표명인 차원열을 지표열로 승격하고, 각 행의
    # 지표를 그 값에서 얻는다(그 열은 부문/품목에서 제외).
    metric_col = None
    for c in label_cols:
        vals = [data_rows[r][c].strip() for r in range(len(data_rows))]
        nonempty = [v for v in vals if v]
        hits = sum(1 for v in nonempty if _pure_metric_label(v))
        if nonempty and hits >= len(nonempty) * 0.6:
            metric_col = c
            break
    if metric_col is not None:
        label_cols = [c for c in label_cols if c != metric_col]

    # 3) 값열 유효성 필터 — 기간(제N기/연도)이 있거나 생산 도메인 키워드(생산/가동/능력/설비)를
    #    가진 열만 '생산 데이터 열'로 채택. 둘 다 없는 열(장부금액·소재지·면적 등)은 버려
    #    유형자산·설비현황 표 오포착을 차단. 채택 열이 하나도 없으면 생산표가 아님(빈 반환).
    def _has_period(c: int) -> bool:
        return any(_PERIOD_GI_RE.search(header_rows[r][c]) or _PERIOD_YEAR_RE.search(header_rows[r][c])
                   for r in range(len(header_rows)))

    def _is_production_col(c: int) -> bool:
        if _has_period(c):
            return True
        head = " ".join(header_rows[r][c] for r in range(len(header_rows)))
        return any(k in head for k in _PRODUCTION_COL_KW)

    val_cols = [c for c in val_cols if _is_production_col(c)]
    if not val_cols:
        return []

    # 현재 '제N기' 최대값 = fiscal_year 로 상대매핑.
    max_gi = None
    for r in header_rows:
        for c in val_cols:
            gm = _PERIOD_GI_RE.search(r[c])
            if gm:
                max_gi = max(max_gi or 0, int(gm.group(1)))

    table_metrics = bt.metric.split("+")

    def col_period(c: int) -> tuple[Optional[str], Optional[int]]:
        label = year = None
        for r in header_rows:
            cell = r[c]
            gm = _PERIOD_GI_RE.search(cell)
            ym = _PERIOD_YEAR_RE.search(cell)
            if gm and label is None:
                label = f"제{gm.group(1)}기"
                if ym:
                    year = int(ym.group(0))
                elif max_gi is not None:
                    year = fiscal_year - (max_gi - int(gm.group(1)))
            elif ym and year is None:
                year = int(ym.group(0))
                if label is None:
                    label = f"{ym.group(0)}년"
        if label is None:
            # 기간 미검출(보조표) → 컬럼헤더 텍스트를 라벨로 보존하되 서술형(단위·산출기준·주소)은
            # 배제. 짧고 의미있는 세부지표명(설비능력수량/가동가능일수/표준생산능력)만 남긴다.
            parts = []
            for r in range(len(header_rows)):
                p = header_rows[r][c].strip().replace("\n", " ")
                if p and len(p) <= 20 and not any(k in p for k in ("단위", "기준", "소재지", "：", ":")):
                    parts.append(p)
            label = " ".join(dict.fromkeys(parts))[:60] or None
        return label, year

    def col_metric(c: int, is_ratio: bool, val: float) -> str:
        head = " ".join(header_rows[r][c] for r in range(len(header_rows)))
        # 1) 명시 키워드(생산능력/생산실적/가동률 등).
        matched = None
        for mk, kws in _METRIC_KEYWORDS:
            if any(k in head for k in kws):
                matched = mk
                break
        # 가동률 라벨인데 값이 비율로 보기엔 너무 크면(>500) 신뢰하지 않음(설비능력수량 등
        # 오검 방지 — 실측 삼화전기 426,624) → 재분류. 단, %기호 없이 순수숫자로만 쓰인 진짜
        # 비율(실측 현대위아 2006 '90.14')은 값 자체가 합리적 범위라 그대로 유지한다.
        if matched == "utilization" and not is_ratio and abs(val) > 500:
            matched = None
        # 2) 헤더 힌트 보강(능력→capacity / 실적·생산량·생산→output).
        if matched is None:
            if "능력" in head:
                matched = "capacity"
            elif any(k in head for k in ("실적", "생산량", "생산")):
                matched = "output"
        # 3) 비율 값은 항상 가동률(캐파/실적 컬럼 아래 %가 오면 그게 가동률).
        if is_ratio:
            return "utilization"
        if matched is not None:
            return matched
        # 4) 폴백: 표 metric(결합표는 비-가동률 우선).
        non_util = [m for m in table_metrics if m != "utilization"]
        return non_util[0] if non_util else "output"

    def col_sublabel(c: int) -> Optional[str]:
        """값열 헤더의 세부축(수량/금액/대 등) — 기간·지표키워드 토큰은 제외. 전치형에서 한 기간에
        수량·금액 두 열이 오는 경우 단위로 구분(그냥 두면 같은 키로 충돌)."""
        for r in range(len(header_rows)):
            t = header_rows[r][c].strip()
            if (t and len(t) <= 6 and not _PERIOD_GI_RE.search(t) and not _PERIOD_YEAR_RE.search(t)
                    and not any(k in t for k in _PRODUCTION_COL_KW)):
                return t
        return None

    # 매출표 가드 — 부문·품목 라벨의 과반이 매출/판매 키워드면 매출실적표로 보고 버린다
    # (융합 소제목 탐지가 생산문단 뒤 매출표를 잘못 잡는 경우 차단).
    sales_rows = sum(
        1 for r in range(len(data_rows))
        if any(k in " ".join(data_rows[r][c] for c in label_cols) for k in _SALES_KW))
    if data_rows and sales_rows >= len(data_rows) / 2:
        return []

    # 원재료 매입처 현황표 가드 — 헤더에 매입처/공급 관련 열이 있으면 생산표가 아니라 매입표.
    header_text = " ".join(header_rows[r][c] for r in range(len(header_rows)) for c in range(ncols))
    if any(k in header_text for k in _PURCHASE_HEADER_KW):
        return []

    # 재무제표 라인항목 가드 — 데이터행 라벨에 순이익/총자산/부채 등이 하나라도 있으면
    # 부문별 재무요약표(생산표 아님)로 보고 버린다(단일 발생만으로 충분히 명확한 신호).
    for r in range(len(data_rows)):
        row_label_text = " ".join(data_rows[r][c] for c in label_cols)
        if any(k in row_label_text for k in _FINANCIAL_STMT_KW):
            return []

    nar_unit = _narrative_unit(bt.narrative)
    rows: list[BizMetricRow] = []
    data_rows = expand_stacked_rows(  # R367
        data_rows, label_cols + ([metric_col] if metric_col is not None else []), val_cols)
    for drow in data_rows:
        labels: list[str] = []
        for c in label_cols:
            v = drow[c].strip()
            if v and (not labels or labels[-1] != v):
                labels.append(v)
        segment = labels[0] if labels else None
        item = labels[1] if len(labels) > 1 else None
        row_unit = drow[unit_col].strip() if unit_col is not None else None
        # 전치형: 이 행의 지표는 구분열 값에서(생산능력/생산실적/가동률).
        row_metric = None
        if metric_col is not None:
            mh = _pure_metric_label(drow[metric_col].strip())
            row_metric = mh[0] if mh else None
            # 전치형 표에서 구분열 값이 지표명이 아닌 행(실측 엠플러스 '기말재고')은 생산지표가
            # 아니다. 그냥 두면 표 metric 폴백으로 capacity/output 에 섞여 집계를 오염시킨다.
            if row_metric is None:
                continue
        if any(is_stacked_amount_cell(drow[c]) for c in val_cols):
            continue  # R366
        for c in val_cols:
            val, is_ratio, inline_unit = _parse_value(
                join_wrapped_number(drow[c]) if _R366_STACKED_ROWS else drow[c])
            if val is None:
                continue
            plabel, pyear = col_period(c)
            if metric_col is not None:
                metric = row_metric or col_metric(c, is_ratio, val)
                # 전치형 지표행(row_metric)이 utilization 이어도 이 열 값이 비율로 보기엔
                # 너무 크면(>500, %기호도 없음) 신뢰 않고 헤더 힌트로 재평가 — row_metric 은
                # col_metric 의 크기가드를 우회하므로 별도 재확인 필요(실측: 현대바이오 2015
                # '가동가능시간' 4,800·'실제가동시간' 4,300이 가동률 4800%/4300%로 오염).
                if metric == "utilization" and not is_ratio and abs(val) > 500:
                    metric = col_metric(c, False, val)
            else:
                metric = col_metric(c, is_ratio, val)
            if metric == "utilization":   # %기호 없이 순수숫자인 가동률도 비율로(예: 71.56/90.14)
                is_ratio = True
            # 비율 값의 단위는 항상 %(부문 단위열이 천배럴이어도 가동률 셀은 %).
            unit = "%" if is_ratio else (row_unit or inline_unit or col_sublabel(c) or nar_unit)
            rows.append(BizMetricRow(
                metric=metric, segment=segment, item=item,
                period_label=plabel, period_year=pyear,
                value=val, unit=unit, is_ratio=is_ratio,
            ))
    return rows


def _clip(v: Optional[str], n: int) -> Optional[str]:
    """DB 컬럼 길이 초과 방어(이질적 표에서 라벨이 주소·설명문이 되는 경우 대비 무손실은
    biz_section_tables.grid 가 보장 — 구조화 행은 안전히 잘라 적재 실패를 막는다)."""
    if v is None:
        return None
    v = v.strip()
    return v[:n] if v else None


def parse_biz_metrics(file_path: Path, corp_code: str, fiscal_year: int) -> tuple[list[dict], list[dict]]:
    """
    파일 하나 → (biz_section_tables 행, biz_metrics 행) 튜플. 수집기(collect_biz_metrics.py)와
    파이프라인이 소비. 원본 grid(무손실) + 구조화 지표행을 함께 반환.

    생산지표(capacity/output/utilization)에 이어 Phase 3 매출지표(metric='sales', channel 세팅)를
    같은 진입점에서 함께 방출한다(PRD 14 §4.3 "동일 sync 진입점") — table_ord 를 이어붙여
    biz_section_tables 유니크(rcept,table_ord) 충돌을 피하고, rcept 단위 delete-then-insert 멱등을
    그대로 재사용(별도 delete 스코프 불필요). 생산 파서의 _SALES_KW 가드는 무변경(매출표를 계속
    배제) — 매출은 이 아래 sales_section 경로로만 캡처되므로 이중 캡처가 없다.
    """
    root = _load_root(file_path)
    if root is None:
        return [], []
    tables = find_biz_subsections(root)
    section_rows: list[dict] = []
    metric_rows: list[dict] = []
    for ord_, bt in enumerate(tables):
        mrows = map_biz_table(bt, fiscal_year)
        section_rows.append({
            "corp_code": corp_code, "fiscal_year": fiscal_year, "table_ord": ord_,
            "metric": _clip(bt.metric, 40), "narrative": bt.narrative, "grid": bt.grid,
            "n_metric_rows": len(mrows),
        })
        for m in mrows:
            metric_rows.append({
                "corp_code": corp_code, "fiscal_year": fiscal_year, "table_ord": ord_,
                "metric": _clip(m.metric, 20), "channel": None,
                "segment": _clip(m.segment, 120),
                "item": _clip(m.item, 150), "period_label": _clip(m.period_label, 60),
                "period_year": m.period_year,
                "value": m.value, "unit": _clip(m.unit, 30), "is_ratio": m.is_ratio,
            })

    # Phase 3 매출표 — 생산표 다음 table_ord 부터 이어붙임(유니크(rcept,table_ord) 무충돌).
    # 이중 캡처 방지는 grid 중복제거가 아니라 창 절단(생산/매출 파서 모두 무관한 순번 소제목
    # 경계에서 창을 자름)이 보장한다 — 한 물리 표는 한 종류 헤딩 창에만 속하므로 겹치지 않는다.
    from fin2.extract.sales_section import extract_sales_from_root
    sales_sec, sales_met = extract_sales_from_root(root, corp_code, fiscal_year, start_ord=len(tables))
    section_rows.extend(sales_sec)
    metric_rows.extend(sales_met)

    # B5 캡션 카탈로그 — Tier1/Tier2/업종특수(제품·원재료 현황/가격추이·생산설비·부문별 재무·
    # 점유율·매출처·투자계획·지식재산권·보험/증권/건설 특수표…). 같은 sync 진입점에 이어붙여
    # rcept 단위 delete-then-insert 멱등과 데일리 배선을 그대로 재사용한다.
    #
    # ★ 이중 캡처 차단은 캡션 키워드가 아니라 **grid 내용 해시**로 한다 — 생산/매출 파서가
    #   헤딩 창 방식이라 같은 물리 표를 카탈로그 주행부가 다시 만날 수 있고, 키워드 목록은
    #   규칙이 늘 때마다 새는 구멍이 생긴다.
    from fin2.extract.biz_catalog import extract_catalog_from_root, grid_key
    seen = {grid_key(s["grid"]) for s in section_rows if s.get("grid")}
    cat_sec, cat_met = extract_catalog_from_root(
        root, corp_code, fiscal_year, start_ord=len(section_rows), seen_grids=seen)
    section_rows.extend(cat_sec)
    metric_rows.extend(cat_met)

    return section_rows, metric_rows
