"""열별 단위 귀속 — 표가 선언한 단위를 **열 단위로** 배분한다(계층2 F1, 2026-07-31).

왜 필요한가 — 실측된 오염
-------------------------
종전에는 표의 첫 금액 배수를 **표의 전 열**에 적용했다. 그래서 비금액 열이 금액으로 둔갑했다.
DB 실측(`scripts/audit_unit_declarations.py --contamination-only`, 2026-07-30):

    비금액 열 표지인데 value_won 이 채워진 행 : 6,130,738 / 93,059 filing
      이자율(%)   185,770 행  최대 2,228,163,141,000,000 원  ← 이자율 5% 가 2,228조원
      지분율(%)   172,943 행  최대   114,869,004,913,000 원

유실은 '없는 것'이지만 오염은 **틀린 값이 들어 있는 것**이라 계층3 이 그대로 소비하면 산출이
틀어진다. 그래서 단위 판정을 표 단위에서 **열 단위**로 내린다.

무엇을 근거로 판정하는가 — 셀 값을 보지 않는다
----------------------------------------------
근거는 **원문이 적어 둔 두 가지**뿐이다:
  ① 표의 단위 선언 토큰 (`amount_normalizer.detect_unit_tokens`)  예 ['천원', 'USD']
  ② 열 헤더 원문 (`report_lines._build_col_labels`)                예 '당분기말>이자율(%)'

셀 값의 크기·소수점으로 "이건 비율 같다"고 추론하지 **않는다**. 그건 계층2 가 금지한 추측이고,
같은 판정을 원문 없이 재현할 수 없다. 열 헤더가 말해주지 않으면 **확정 못 함(NULL)** 으로 둔다.

미확정을 NULL 로 두는 것이 정보 손실이 아닌 이유
------------------------------------------------
같은 커밋에서 `value_raw`(셀 원문 문자열)를 함께 적재한다. value_won 이 NULL 이어도 원문
숫자는 그대로 남으므로, 계층3 이 나중에 표제·주석 문맥을 보고 해석할 수 있다. 즉 이 모듈의
NULL 은 "값이 없다"가 아니라 **"계층2 가 단위를 확정하지 못했다"**는 정직한 표시다.
"""
from __future__ import annotations

import re
import unicodedata

from parser.common.amount_normalizer import _money_multiplier, detect_unit_tokens

# ── 열 헤더 표지 ───────────────────────────────────────────────────────
# 비금액 표지. **여기에 걸리면 어떤 선언이든 value_won 을 채우지 않는다** — 금액단독 선언
# 표 안에 비율 열이 섞인 경우(census §2-2 의 후자 6.13M 행)가 이 규칙으로 잡힌다.
#
# ★ 오염 실측(2026-07-30)에 쓰인 패턴을 **그대로** 접두로 둔다. 감사 도구와 정의가 갈리면
#   "오염 = 0" 을 같은 잣대로 확인할 수 없다(`audit_unit_declarations` 가 이 상수를 import).
CONTAMINATION_MARKERS = r"%|비율|이자율|할인율|지분율|주당|수량|주수|배수|USD|EUR|JPY|외화"

# ★그러나 로더는 '%' 를 그대로 쓰지 않는다 — 원문 대조에서 **거짓양성**이 나왔다:
#   '당반기말>10%상승' (환위험 민감도 표의 시나리오 열)은 **천원 금액** 열인데 '%' 가 있다.
#   즉 오염 실측 6,130,738 행에는 이런 거짓양성이 섞여 있다(그만큼 실제 오염은 더 적다).
#   그래서 '%' 는 **단위 표기로 쓰인 경우만** 비금액으로 본다: '(%)' · 라벨 끝의 '%' · 율/률.
_PCT_AS_UNIT = r"\(\s*%\s*\)|%\s*$|율|률"

# 로더가 추가로 비금액으로 보는 표지(오염 실측 정의는 위 상수로 고정하고, 여기서 넓힌다).
#
# ★ 넓힐 때의 함정 — **기간 표지를 비금액으로 넣으면 안 된다.** 유동성위험 만기분석 표는
#   열이 '6개월이내 / 6-12개월 / 1-2년' 인데 그 칸의 값은 **천원 금액**이다(실측: 성일하이텍
#   34번 주석). 초안에 `개월|년|기간` 을 넣었다가 이 표들의 금액을 전부 NULL 로 만들 참이었다.
#   그래서 여기에는 **그 자체로 비금액인 표지만** 둔다(비율·주식수·외화·수량).
# R420: the '투입변수의 범위' column of a fair-value table prints valuation inputs (기준가 1,121.66, 할인율 14.12%), never amounts
_R420_INPUT_RANGE = True
_R422_MORE_CURRENCIES = True
_EXTRA_NON_MONEY = (
    (r"투입변수의\s*범위|" if _R420_INPUT_RANGE else "")
    + r"주식수|소유주식|보유주식|발행주식|의결권|주식총수"
    r"|일수|적수|CNY|HKD|GBP|CHF|VND|IDR|천주|백만주|인원|건수|톤"
    # R422: more currency codes as column headers of a foreign-currency table ('적용환율' row: MXN 1279.25 was stored as 1,279 won)
    + (r"|(?<![A-Za-z])(?:MXN|AUD|CAD|SGD|THB|MYR|INR|PHP|RUB|BRL|TWD|NZD|SEK|NOK|DKK|PLN|HUF|ZAR|AED|SAR|KZT|CZK|EGP)(?![A-Za-z])" if _R422_MORE_CURRENCIES else "")
    # ★외화 표기 — 원문 대조에서 잡은 오염: '계약금액($)' 열(USD 1,000,000)에 천원 배수가
    #   적용돼 10억원으로 들어갔다(에쎈테크 20150817000851 18.파생상품). '금액' 이라는 단어가
    #   있어도 통화가 원이 아니면 원 단위 금액이 아니다.
    + r"|\$|달러|USD|EUR|JPY|위안|엔화"
)
# '%' 만 위 `_PCT_AS_UNIT` 로 좁히고 나머지 표지는 그대로 쓴다.
# R303: a '가중치' (weight) column of a weighted-average share table holds ratios ('1.00', '0.63'); R158 took
# '1.00' for a broken thousands cell and replaced it by the digits of the row's '10,000,000' (린드먼아시아
# 20190813000234 table 139). Switch for the A/B.
_R303_WEIGHT_COLS = True
NON_MONEY_COL_RE = re.compile(
    _PCT_AS_UNIT + "|" + r"비율|이자율|할인율|지분율|주당|수량|주수|배수|USD|EUR|JPY|외화"
    + (r"|가중치" if _R303_WEIGHT_COLS else "")
    + "|" + _EXTRA_NON_MONEY)

# 금액 표지 — **혼합 선언에서 양의 근거가 필요할 때만** 쓴다.
#
# ★기간 표지(당기·전기·기초·기말·제N기)는 여기에 넣지 않는다. 그건 "이 열이 언제인가"만
#  말해주고 "금액인가"는 말해주지 않는다 — '(단위: 주, 원)' 주식선택권 표의 기초/기말 열은
#  **주식수**다. 혼합 선언에서 요구하는 것은 시점이 아니라 **금액이라는 명시적 어휘**다.
_MONEY_COL_RE = re.compile(
    r"금액|장부금액|공정가치|취득원가|잔액|평가액|환산액|원화|외화금액"
    r"|매출|수익|비용|원가|손익|이익|손실|배당금|보상원가"
    r"|자산|부채|자본|차입금|사채|대출|보증|충당금|현금|채권|채무|리스"
    r"|\(원\)|\(천원\)|\(백만원\)|\(억원\)"
    # 한글 열 이름이 '…금'·'…액' 으로 끝나면 금액이다(실측: 출자약정금·주식발행초과금·
    # 누적출자금액·미실행잔액). 이 규칙이 없으면 혼합 선언 표에서 이런 열이 전부
    # undetermined 로 비워졌다(F1 초판 표본에서 확인).
    r"|[가-힣]금$|[가-힣]액$"
)

# ── 외화 표시 재무제표 ─────────────────────────────────────────────────
# 국내 기업이 **표시통화를 외화로** 쓰는 경우가 있다(실측 아남전자 008700: 2019 사업연도부터
# 본문 8표 전부 '(단위 : USD)'). 종전에는 'USD' 에 원화 배수가 없어 `NON_MONEY_ONLY` 로
# 분류돼 표 전체가 보류됐다 — 즉 **숫자를 못 읽은 게 아니라 통화를 표현할 방법이 없어서**
# 버린 것이다(2019~2026 정기보고서 30건이 report_lines 0 행).
#
# 사용자 결정 2026-08-05 — 환산하지 않고 **표시통화 금액 그대로** value_won 에 담고,
# 그 사실을 행에서 바로 알 수 있게 `unit_source='fx_declared'` 로 표시한다. 통화 코드는
# 표 단위 사실이므로 `report_tables.currency` 에 적는다(행마다 반복하지 않는다 — F3 원칙).
#
# ⚠ 적용 범위를 **외화 단독 선언으로만** 좁힌다. '1USD, 천원' 처럼 원화와 섞인 선언
#   (주석표 대부분, 실측 137,680표 중 다수)은 **건드리지 않는다** — 그런 표는 원화 열만
#   적재되고 USD 셀은 원문이 'USD 12,000,000' 처럼 통화 접두를 달고 있어 금액 정규식에
#   걸리지 않는다. 이미 올바르게 동작하므로 손대면 오히려 위험하다.
FX_CODES = ("USD", "EUR", "JPY", "CNY", "HKD", "GBP", "CHF", "VND", "IDR", "SGD", "AUD")
# 토큰 형태: 'USD' · '천USD' · '백만USD' · '천/USD'(스케일 접두 또는 슬래시 표기).
_FX_TOKEN_RE = re.compile(
    r"^[(（]?\s*(천|만|백만|억)?\s*[/／]?\s*(" + "|".join(FX_CODES) + r")\s*[)）]?[.,]?$",
    re.I)
_FX_SCALE = {None: 1, "천": 1_000, "만": 10_000, "백만": 1_000_000, "억": 100_000_000}


def fx_token(tok: str) -> tuple[str, int] | None:
    """외화 단위 토큰 → (통화코드, 스케일). 외화가 아니면 None.

    '(단위 : USD)' → ('USD', 1) · '천USD' → ('USD', 1000) · '천/USD' → ('USD', 1000)
    """
    m = _FX_TOKEN_RE.match(tok.strip())
    if not m:
        return None
    return m.group(2).upper(), _FX_SCALE[m.group(1)]


# 선언 분류
MONEY_ONLY = "money_only"
NON_MONEY_ONLY = "non_money"
MIXED = "mixed"
UNDECLARED = "undeclared"
# 외화 **단독** 선언 — 원화 토큰이 없고 외화 토큰만 있는 표(위 설명 참고).
FX_ONLY = "fx_only"

# unit_source 값(DB 에 그대로 들어간다) — 그 행의 value_won 이 어떤 근거로 채워졌는가/왜 비었나.
SRC_DECLARED = "declared"        # 표 선언 배수 적용(금액단독)
SRC_INHERITED = "inherited"      # 앞선 **선언 전용 표**의 단위를 상속(D1) — 표 자신의 선언 아님
SRC_COL_MONEY = "col_money"      # 혼합 선언 + 열 헤더가 금액이라고 말함
SRC_NON_MONEY = "non_monetary"   # 비금액 열/표 — value_won 없음(원문은 value_raw)
SRC_UNDET = "undetermined"       # 단위 확정 못 함 — value_won 없음(원문은 value_raw)
SRC_UNDECLARED = "undeclared"    # 표에 단위 선언 자체가 없음 — value_won 없음
# ★외화 표시 — value_won 에 **표시통화 금액 그대로** 들어간다(원화 환산 아님).
#   통화 코드는 report_tables.currency. 계층3 소비자는 기본적으로 이 행을 걸러야 한다.
SRC_FX = "fx_declared"


def classify_tokens(tokens: list[str]) -> str:
    """선언 토큰 목록 → 분류(MONEY_ONLY / FX_ONLY / NON_MONEY_ONLY / MIXED / UNDECLARED).

    ★ FX_ONLY 는 **원화 토큰이 하나도 없고** 외화 토큰이 있을 때만이다. 원화가 섞이면
      (예 '1USD, 천원') 종전대로 MIXED — 그 표는 열 헤더로 원화 열만 골라 적재한다.
    """
    if not tokens:
        return UNDECLARED
    money = [t for t in tokens if _money_multiplier(t) is not None]
    if money and len(money) == len(tokens):
        return MONEY_ONLY
    if money:
        return MIXED
    if any(fx_token(t) for t in tokens):
        return FX_ONLY
    return NON_MONEY_ONLY


# R305 — a scale word printed apart from the currency code ('(단위 : 천, USD)', '(단위: 천 USD)',
# '(단위: USD 천)') is the scale of that currency. It used to be dropped, so 3,052,266 천USD was
# stored as 3,052,266 USD (두산밥캣 note and statement rows, unit_source='fx_declared'). Switch for the A/B.
_R305_SPLIT_FX_SCALE = True
_FX_SCALE_WORDS = {"천": 1_000, "만": 10_000, "백만": 1_000_000, "억": 100_000_000}
_FX_CODE_THEN_SCALE_RE = re.compile(
    r"^[(（]?\s*(" + "|".join(FX_CODES) + r")\s*(천|만|백만|억)\s*[)）]?$", re.I)


def first_fx(tokens: list[str]) -> tuple[str, int] | None:
    """선언의 첫 외화 토큰 → (통화코드, 스케일). 없으면 None."""
    for i, t in enumerate(tokens):
        fx = fx_token(t)
        if fx:
            if _R305_SPLIT_FX_SCALE and fx[1] == 1:
                if i > 0 and tokens[i - 1].strip() in _FX_SCALE_WORDS:
                    return fx[0], _FX_SCALE_WORDS[tokens[i - 1].strip()]
                if i + 1 < len(tokens) and tokens[i + 1].strip() in _FX_SCALE_WORDS:
                    return fx[0], _FX_SCALE_WORDS[tokens[i + 1].strip()]
            return fx
        if _R305_SPLIT_FX_SCALE:
            m = _FX_CODE_THEN_SCALE_RE.match(t.strip())
            if m:
                return m.group(1).upper(), _FX_SCALE_WORDS[m.group(2)]
    return None


def first_money_multiplier(tokens: list[str]) -> int | None:
    for t in tokens:
        m = _money_multiplier(t)
        if m is not None:
            return m
    return None


# DART 서식은 한글 자간에 공백을 넣는다 — 실측 열 헤더 '금 액' · '지 분 율' · '당 반 기 말'.
# 정규화 없이 매칭하면 '지 분 율' 이 비금액 표지에 걸리지 않아 **오염이 그대로 통과**한다
# (원문 대조에서 실제로 잡혔다: 에쎈테크 20150817000851 주주현황 표).
_HANGUL_GAP_RE = re.compile(r"(?<=[가-힣])\s+(?=[가-힣])")


def normalize_col_label(col_label: str | None) -> str:
    """열 헤더를 표지 매칭용으로 정규화 — 한글 자간 공백만 제거(원문은 보존, 판단 아님)."""
    if not col_label:
        return ""
    return _HANGUL_GAP_RE.sub("", col_label)


def label_segments(col_label: str | None) -> list[str]:
    """다단 헤더('당기말>지분율(%)')를 단별로 쪼갠다. **단위 선언 단은 버린다.**

    ★ 왜 버리는가: `_build_col_labels` 는 헤더 행을 위→아래로 이어 붙이므로 표의 단위 선언
      줄이 열 라벨의 접두가 되는 일이 흔하다 — '(원화단위: 백만원, 외화단위: 백만단위)>당기
      출자약정금'. 여기서 '외화' 는 **열의 성격이 아니라 표의 선언**이라, 그대로 매칭하면
      원화 금액 열이 외화로 오판돼 value_won 이 비었다(F1 초판 표본 실측 71 행).
    """
    s = normalize_col_label(col_label)
    if not s:
        return []
    return [seg for seg in s.split(">") if seg and "단위" not in seg]


# R292 - "환율변동" / "환율변동효과" / "환산차이" name an AMOUNT (the effect of exchange-rate changes in
# a roll-forward, 비현금변동>환율변동), but the "율" in them matched the rate marker and the whole
# column was stored NULL (value_raw only): 507 + 222 cells in a 400-filing sample. Only these words are
# removed before the marker test; "환율" / "계약환율" / "약정환율" (the rate itself), "지분율", "이자율",
# "진행률" are untouched, and a "%" next to them still marks the column non-monetary.
_FX_AMOUNT_WORDS_RE = re.compile(r"환율\s*(?:변동|효과|차이|조정|평가)(?:\s*효과)?|환산\s*(?:차이|손익)")


# R298 - an area column ('면적(㎡)', '㎥') is no amount: with a 천원 table declaration its 7,494 ㎡ was stored as 7,494,000 won
# (진바이오텍 20220318000006 table 30; 14,003 cells in 1,642 filings carry '㎡' in the column header, 11,500 cells '면적').
_R298_AREA_COLUMNS = True
_AREA_COL_RE = re.compile(r"㎡|㎥|면적")


# R428 (2026-12-17, 이엠앤아이 20210324000850 table 11): an expected-credit-loss table prints a RATE row ('채무불이행율 | 2.2% |
# 49.7% | ...') above its 총 장부금액 / 손실충당금 rows; the header split takes it for a header row, so the column path ends
# in a bare percentage ('(단위: 천원)>3개월 이내 정상>당기말 매출채권>2.2%') and the '%'-at-the-end test stored every 천원 amount of
# the column as non-monetary (value_won NULL, 282,291 comma-grouped cells in 14,240 filings). A path segment that is only a
# number and '%' is such a folded rate row, not a unit mark: it no longer makes the column non-monetary. A column whose
# ONLY segment is a bare percentage keeps the old reading.
_R428_BARE_PCT_SEGMENT = True
_BARE_PCT_SEG_RE = re.compile(r"^\s*[-+]?\d[\d,]*(?:\.\d+)?\s*%\s*(?:\(\s*\*\s*\d*\s*\))?\s*$")


# R441 (2026-12-23, 해성옵틱스 20210817001470 table 43): '일수' / '적수' in the column path made the column non-monetary at ANY
# level, but (a) '연체된 일수>12개월 초과' / '경과일수>…' / '채권발생일수>…' name an AGING GROUP whose child columns hold amounts
# (131,062 comma-grouped cells in 4,598 filings stored value_won NULL), and (b) two words only CONTAIN the markers by chance:
# '모바일수익' / '2018년 01월 01일 수정 후' ('일수'), '누적수익·누적수입·누적수령액' ('적수'; 누적수익 alone 12,905 cells).
# An aging-group word in a NON-LEAF segment no longer counts (the leaf decides); in the LEAF segment it still does ('연체일수' =
# a day count), as does a bare parent '일수'/'가중평균일수' (real day counts). Switch for the A/B.
_R441_AGING_GROUP_AND_FALSE_FRIENDS = True
_R441_AGING_GROUP_RE = re.compile(r"(?:연체|경과|발생|연령)[\s\w()가-힣]{0,8}?일수")
_R441_FALSE_FRIEND_RE = re.compile(r"모바일수익|일수정|누적수(?=[익입령])")


def _r441_clean(seg: str, non_leaf: bool) -> str:
    """R441 - the segment text the non-money markers are searched in (see the switch above)."""
    if not _R441_AGING_GROUP_AND_FALSE_FRIENDS:
        return seg
    seg = _R441_FALSE_FRIEND_RE.sub("", seg)
    return _R441_AGING_GROUP_RE.sub("", seg) if non_leaf else seg


# R458 (2026-12-27, POSCO홀딩스 20150331003151 table 108): '이자율' inside a segment that NAMES a group of amounts is no rate mark -
# '고정이자율' / '변동이자율: ' (the interest-bearing assets and debts by rate type), '이자율 관련' / '이자율스왑' / '이자율위험'
# (derivatives and exposures by risk), '이자율 1% 상승시' (sensitivity), '유효이자율법에 따른 이자수익' / '유효이자율 상각'.
# About 130,000 comma-grouped amounts in 12,000 filings were stored value_won NULL. A bare '이자율', '이자율(%)', '고정이자율(%)' and
# sentences (over 40 characters) keep the old reading. Cells of such a column that print a rate stay non-monetary
# (`cell_stays_non_money`). Switch for the A/B.
_R458_INTEREST_RATE_GROUP_NAMES = True
_R458_MAX_SEGMENT = 40
_R458_GROUP_NAME_RE = re.compile(
    r"유효이자율(?=상각|조정|(?:법|적용)[^%]*(?:이자수익|이자비용|금융수익|금융비용|상각|조정))"
    r"|(?:고정|변동)이자율(?=$|[\]>:;)*]|\((?:\*|주)|금융|조건|부?차입금)"
    r"|이자율(?=(?:변동)?위험|관련|유형|(?:통화)?스왑|파생"
    r"|\d+(?:\.\d+)?(?:%|bp)p?(?:상승|하락|변동|증가|감소)|(?:변동|상승|하락)(?:$|시|에|[(:]))", re.I)


def _r458_clean(seg: str) -> str:
    """R458 - the segment without the '이자율' of an amount-group name (see the switch above)."""
    if "이자율" not in re.sub(r"\s+", "", seg):
        return seg
    s = re.sub(r"\s+", "", seg)
    return seg if len(s) > _R458_MAX_SEGMENT else _R458_GROUP_NAME_RE.sub("", s)


def _non_money(col_label: str | None, group_names: bool) -> bool:
    segs = label_segments(col_label)
    last = len(segs) - 1

    def text_of(i: int, seg: str) -> str:
        s = _r441_clean(_FX_AMOUNT_WORDS_RE.sub("", seg), i < last)
        return _r458_clean(s) if group_names else s

    return any((NON_MONEY_COL_RE.search(text_of(i, seg))
                and not (_R428_BARE_PCT_SEGMENT and len(segs) > 1 and _BARE_PCT_SEG_RE.match(seg)))
               or (_R298_AREA_COLUMNS and _AREA_COL_RE.search(seg))
               for i, seg in enumerate(segs))


def column_is_non_money(col_label: str | None) -> bool:
    """열 헤더 원문이 **비금액이라고 말하는가**. 헤더가 없으면 말해주는 것이 없다 → False.

    어느 단에서든 비금액 표지가 나오면 비금액으로 본다 — '전기말>지분율(%)' 처럼 상위 단이
    기간이고 하위 단이 비율인 경우를 잡아야 한다.
    """
    return _non_money(col_label, _R458_INTEREST_RATE_GROUP_NAMES)


def column_is_interest_rate_group(col_label: str | None) -> bool:
    """R458 - True when only R458 makes the column an amount column: such a column can hold rates too, so its cells
    are checked one by one (`cell_stays_non_money`) and its '.' cells are never repaired (R293)."""
    return (_R458_INTEREST_RATE_GROUP_NAMES and bool(col_label)
            and _non_money(col_label, False) and not _non_money(col_label, True))


_R458_RATE_ROW_RE = re.compile(r"(?:율|률|금리)(?:\([^()]*\)|\[[^\[\]]*\]|\*+\d*)*:?$")
_R458_OTHER_UNIT_ROW_RE = re.compile(
    r"(?<![A-Za-z])(?:" + "|".join(FX_CODES) + r")(?![A-Za-z])|주식수|주식의수|수량")


def cell_stays_non_money(row_label: str | None, raw: str | None) -> bool:
    """R458 - a cell of an interest-rate group column that is no won amount: printed with '.' or '%' ('0.0372', '3.5%'), or in a
    row that names a rate ('차입금, 이자율'), a foreign currency ('계약금액 [USD, 천]') or a share count."""
    if re.search(r"[.%％]", raw or ""):
        return True
    row = re.sub(r"\s+", "", (row_label or "").split(">")[-1])
    return bool(_R458_RATE_ROW_RE.search(row) or _R458_OTHER_UNIT_ROW_RE.search(row))


# R531 (2027-01-01, 케이프 20140829001537 table 37 '이자율 | 만기 | 당반기말', 캠시스 20140829001724): a maturity column of a 천원 table prints
# bare years ('2014'), which got the table unit: 2014 stored as 2,014,000 won (5,796 cells in 537 filings). Such a cell is a date: value_won
# NULL, the print stays in value_raw. Both must hold: the innermost header IS a maturity / expiry name (not '만기보유금융자산', '만기 합계' or
# the '1년이내' columns of a maturity analysis) and the cell is exactly four digits 1990-2070 without a comma. Switch for the A/B.
_R531_MATURITY_YEAR_CELLS = True
_R531_COL_RE = re.compile(
    r"(?:차입금,)?(?:최장)?(?:만기|만료)(?:일자|일|연도|년도|월|시기)?(?:\((?:년|년도|연도|\*+\d*|주\d*)\))*")
_R531_YEAR_RE = re.compile(r"199\d|20[0-6]\d|2070")


# R531-b (2027-01-02): two more prints of the same date. (a) year.month '2016.12' (에스앤에스텍, 아미코젠): decided by the cell alone, like the bare
# year. (b) a year with a thousands comma '2,029' (한국전력 20240318000954, 영풍 20240312000923): looks like an amount, so the whole column must
# agree - at least two cells print a year or a date and no cell prints any other number. Switch for the A/B.
_R531B_YEAR_MONTH_AND_COMMA_YEAR = True
_R531B_YEAR_MONTH_RE = re.compile(r"(?:199\d|20[0-6]\d|2070)\s*\.\s*(?:0?[1-9]|1[0-2])\.?")
_R531B_COMMA_YEAR_RE = re.compile(r"1,99\d|2,0[0-6]\d|2,070")
_R531B_DATE_TOKEN_RE = re.compile(
    r"(?:199\d|20[0-9]\d|1,99\d|2,0[0-6]\d|2,070)(?:년|[.\-/](?:0?[1-9]|1[0-2])(?![\d,]))?(?:(?:[.\-/])?(?:0?[1-9]|[12]\d|3[01])(?![\d,])일?)?"
    r"(?:(?:0?[1-9]|1[0-2])월)?(?:(?:0?[1-9]|[12]\d|3[01])일)?\.?")


def _is_maturity_column(col_label: str | None) -> bool:
    return bool(col_label and _R531_COL_RE.fullmatch(re.sub(r"\s+", "", col_label.split(">")[-1])))


def column_prints_only_years(col_label: str | None, cells) -> bool:
    """R531-b - a maturity column with at least two year / date cells and no cell printing any other number."""
    if not (_R531B_YEAR_MONTH_AND_COMMA_YEAR and _is_maturity_column(col_label)):
        return False
    n = 0
    for cell in cells:
        s = re.sub(r"\s+", "", cell or "")
        if not re.search(r"\d", s):
            continue
        rest = _R531B_DATE_TOKEN_RE.sub("", s)
        if re.search(r"\d", rest):
            return False
        n += 1
    return n >= 2


def cell_is_maturity_year(col_label: str | None, raw: str | None, year_column: bool = False) -> bool:
    """R531 - a bare year printed in a maturity / expiry column: a date, no amount. R531-b: also '2016.12', and '2,029' when
    `year_column` (see column_prints_only_years)."""
    s = (raw or "").strip()
    is_year = bool(_R531_YEAR_RE.fullmatch(s)) or (_R531B_YEAR_MONTH_AND_COMMA_YEAR and bool(
        _R531B_YEAR_MONTH_RE.fullmatch(s) or (year_column and _R531B_COMMA_YEAR_RE.fullmatch(s))))
    return _R531_MATURITY_YEAR_CELLS and is_year and _is_maturity_column(col_label)


# R473 (2026-12-28, 20221114002298 table 214, 20260318001110 table 744): '이자율' is the ONLY non-money mark of the column path and
# the cells themselves print amounts - '자산>매매목적>이자율' (interest-rate derivatives), a sensitivity sentence over 40 characters
# ('... 이자율이 1% 변동시 ... 손익에 미치는 영향'), '대체지표 이자율로의 전환대상>부채', '이자율(%)>사채액면금액'. The name alone cannot tell such a
# column from a rate column, the print can: no interest rate is 1,000 or more. So the column is an amount column when it prints a
# comma-grouped amount and no cell with '%' or a decimal. Any other mark (USD, 외화, 할인율, 수량, '이자율(%)' as the leaf) and
# sentences about something else (option pricing inputs, bond terms) keep the column non-monetary. Switch for the A/B.
_R473_RATE_WORD_WITH_AMOUNT_CELLS = True
_R473_SENSITIVITY_RE = re.compile(
    r"(?:변동|상승|하락|증가|감소|높거나|낮은).*(?:영향|손익|자본|이익|비용|현금흐름)|민감도")
_R473_SENTENCE_WORDS_RE = re.compile(r"이자율|환율|세율")
_R473_RATE_PARENT_RE = re.compile(r"연?이자율\(연?%\)(?:\([^()]*\))?")
_R473_AMOUNT_CELL_RE = re.compile(r"[(\-−△▲\s]*\d{1,3}(?:,\d{3})+\s*\)?\s*")
_R473_RATE_CELL_RE = re.compile(r"[%％]|\d\.\d")


def column_mark_is_rate_word_only(col_label: str | None) -> bool:
    """R473 - True when the column is non-monetary only because its path says '이자율'."""
    if not (_R473_RATE_WORD_WITH_AMOUNT_CELLS and col_label and "이자율" in re.sub(r"\s+", "", col_label)
            and column_is_non_money(col_label)):
        return False
    segs = label_segments(col_label)
    out = []
    for i, seg in enumerate(segs):
        s = re.sub(r"\s+", "", seg)
        if "이자율" in s:
            if len(s) > _R458_MAX_SEGMENT:
                if _R473_SENSITIVITY_RE.search(s):
                    s = _R473_SENTENCE_WORDS_RE.sub("", s)
            elif i < len(segs) - 1 and _R473_RATE_PARENT_RE.fullmatch(s) and _MONEY_COL_RE.search(segs[-1]):
                s = ""
            else:
                s = _r458_clean(s).replace("이자율", "")
        else:
            s = seg
        out.append(s or "-")
    return not _non_money(">".join(out), _R458_INTEREST_RATE_GROUP_NAMES)


def cells_print_amounts(raws) -> bool:
    """R473 - the printed cells of one column hold a comma-grouped amount and no rate ('3.5%', '0.0372')."""
    raws = [r for r in raws if r]
    return (any(_R473_AMOUNT_CELL_RE.fullmatch(r) for r in raws)
            and not any(_R473_RATE_CELL_RE.search(r) for r in raws))


# R497 (2026-12-31, 한화비전 20260316001204 table 25): a ROW that says its amounts are won ('외화금융자산, 원화환산금액', '원화환산액',
# '합계(원화 환산액)', '원화금액') is printed in the table's won unit even in a column named after a currency ('USD', '외화예금>JPY'): the
# code tells which currency was converted. Such cells were stored value_won NULL while the '그 밖의 통화' / 합계 cells of the same row
# were read. Only a currency mark is set aside: a rate, share-count or '%' mark keeps the column non-monetary, and so does a column that
# calls itself the foreign amount ('외화금액', '계약금액(USD)'), which contradicts the row. Switch for the A/B.
_R497_WON_EQUIVALENT_ROWS = True
_R497_CODE = (r"(?<![A-Za-z])(?:USD|EUR|JPY|CNY|HKD|GBP|CHF|VND|IDR|MXN|AUD|CAD|SGD|THB|MYR|INR|PHP|RUB|BRL|TWD|NZD|SEK|NOK|DKK|PLN|HUF"
              r"|ZAR|AED|SAR|KZT|CZK|EGP)(?![A-Za-z])")
_R497_CURRENCY_MARK_RE = re.compile(_R497_CODE + r"|US\$|\$|달러|위안|엔화|외화")
_R497_FOREIGN_AMOUNT_COL_RE = re.compile(
    r"외화(?:표시|환산|계약|약정)?(?:금액|잔액|액)|기초통화|(?:금액|액|한도|잔액)[(\[](?:외화|\$|US\$|달러|(?:천|백만)?" + _R497_CODE + ")")
_R497_ROW_RE = re.compile(
    r".{0,40}?원화(?:(?:환산|상당)(?:합계)?(?:금액|액)|금액)(?:합계)?(?:_(?:자산|부채)|\((?:자산|부채)\))?\)?(?:," + _R497_CODE + r")?"
    r"(?:\((?:단위:?)?(?P<unit>원|천원|백만원|억원)\))?(?:\((?:\*+\d*|주\d*)\)|\*+\d*)*:?")
_R497_OTHER_LEAF_RE = re.compile(_R497_CODE + r"|\$|달러|외화(?:표시|환산)?(?:금액|액)|기초통화|율|률|금리|주식|수량|%")
_R497_UNITS = {"원": 1, "천원": 1_000, "백만원": 1_000_000, "억원": 100_000_000}


def won_equivalent_row_unit(row_label: str | None) -> int | None:
    """R497 - None when the row does not say its amounts are won; else the multiplier it prints for itself, 0 when it prints none.
    A parent segment counts too ('외화금융자산, 원화환산금액>현금성자산') unless the leaf names a currency, a rate or a count."""
    if not _R497_WON_EQUIVALENT_ROWS or not row_label or "원화" not in re.sub(r"\s+", "", row_label):
        return None
    segs = [re.sub(r"\s+", "", s) for s in row_label.split(">")]
    m = _R497_ROW_RE.fullmatch(segs[-1])
    if m is None and not _R497_OTHER_LEAF_RE.search(segs[-1]):
        m = next((x for s in segs[:-1] if (x := _R497_ROW_RE.fullmatch(s))), None)
    if m is None:
        return None
    return _R497_UNITS[m["unit"]] if m["unit"] else 0


def column_mark_is_currency_only(col_label: str | None) -> bool:
    """R497 - True when the column is non-monetary only because its path names a currency."""
    if not col_label or not column_is_non_money(col_label):
        return False
    segs = label_segments(col_label)
    if any(_R497_FOREIGN_AMOUNT_COL_RE.search(re.sub(r"\s+", "", s)) for s in segs):
        return False
    return not column_is_non_money(">".join(_R497_CURRENCY_MARK_RE.sub("", s) or "-" for s in segs))


# R514 (2027-01-01, 한화엔진 20160516002971 table 122 '(단위 : USD, EUR, JPY, 천원)', row 'KEB하나은행 | USD | 24,634,980'): a commitment /
# guarantee table prints the currency of each ROW in its own column and one amount column for all of them. The declaration names that
# currency beside 천원, so the USD row is in USD, but the amount column got the won unit: 24,634,980 USD stored as 24,634,980,000 won.
# Such a cell is no won amount (value_won NULL, print in value_raw, foreign amount in note_fx_amounts). Only where the declared
# currency has no other place in the table (no foreign column, no won-equivalent column) and the column is a limit, guarantee,
# drawn or plain amount. Valuation, gain/loss and asset/liability columns keep the won reading: there the currency rows add up to
# the printed total (668 of the 678 columns where they do), so the code names the exposure, not the unit. Switch for the A/B.
_R514_CURRENCY_CODE_ROWS = True
_R514_ROW_RE = re.compile(r"[(\[]?(" + _R497_CODE + r"|RMB)[)\]]?")
_R514_NOT_ROW_RE = re.compile(r"원화|환산|환율|민감도")
_R514_OTHER_READING_COL_RE = re.compile(_R497_CODE + r"|RMB|\$|달러|외화|엔화|위안|유로|원화|환산|환율|KRW")
_R514_COL_RE = re.compile(r"한도|약정|보증(?!금$)|실행|사용|최고액|부보|담보|설정|차입금|대출|여신|잔액|잔여|계약금액|^금액")
_R514_NOT_COL_RE = re.compile(r"손익|이익|손실|평가|공정가치|장부|자산|부채|자본|매도|매입")
_R514_NAMES = {"USD": ("USD", "달러", "US$"), "EUR": ("EUR", "유로"), "JPY": ("JPY", "엔"), "CNY": ("CNY", "RMB", "위안"),
               "RMB": ("RMB", "CNY", "위안")}


def row_currency_code(row_label: str | None) -> str | None:
    """R514 - the currency code that is the whole last segment of the row label ('KEB하나은행>USD'), else None."""
    if not row_label or _R514_NOT_ROW_RE.search(re.sub(r"\s+", "", row_label)):
        return None
    m = _R514_ROW_RE.fullmatch(row_label.split(">")[-1].strip())
    return m.group(1) if m else None


# R300 - a ROW whose label (last segment) names a share count ('발행주식수', '가중평균유통보통주식수(주)',
# '발행한 주식의 수') holds shares, not won, whatever the column header says: the header of such a table
# is the period ('당분기말>50,000,000주>500원'), so the column rule above never fires and the count was
# multiplied like money (6,530,014 shares stored as 6,530,014,000 won, 네이블 20211111000269).
_R300_SHARE_COUNT_ROWS = True
_SHARE_COUNT_ROW_RE = re.compile(
    r"(?:주식수|주식\s*의\s*수|주식\s*의\s*총\s*수|주식총수)\s*(?:\(\s*[주천백만]*주?\s*\))?\s*(?:\(\s*\*\s*\d*\s*\))?\s*$")


def row_label_is_share_count(label: str | None) -> bool:
    if not _R300_SHARE_COUNT_ROWS or not label:
        return False
    return bool(_SHARE_COUNT_ROW_RE.search(label.split(">")[-1].strip()))


# R508 (2027-01-01, HMM 20170331005062 '유통보통주식수(단위:천주)(*2)' 93,294 stored as 93,294,000,000): R300 / R302 knew only a
# few tails behind the share-count word, so a footnote '(주1)', a formula mark '(B)(*)', '(보통주)', '㈜' or the spelling '주식 수'
# turned the count back into money. (a) A share unit the row prints for itself holds in any column. (b) A share-count name with
# another tail is a count too, unless the innermost column header is an amount or a bracket names money ('기초발행주식수(자본금)').
_R508_SHARE_COUNT_TAILS = True
_R508_NOTE = r"(?:\([^()]*\)|\[[^\[\]]*\]|\*+\d*)*:?"
_R508_UNIT_RE = re.compile(r"\(단위[:;]?(?:천|만|백만)?주(?:[,/]좌)?\)" + _R508_NOTE + "$")
_R508_NAME_RE = re.compile(
    r"(?:주식(?:의)?(?:총)?수(?:량)?(?:의(?:기초|기말)?수량)?)(?P<tail>(?:[-:,]?(?:보통주식?|\d*우선주식?|구형우선주))?\d?" + _R508_NOTE + ")$")
_R508_MONEY_TAIL_RE = re.compile(r"원\)|원\]|원/|금액|가액|가격|자본금|이익|손익|손실|율|%|달러|USD")
# Only the INNERMOST header counts: '장부금액>공시금액>누적', '제1회 전환사채', '당기순손익' stand over plain counts (2,900 cells read).
_R508_AMOUNT_COL_RE = re.compile(
    r"(?:자본금|주식발행초과금|자본잉여금|이익잉여금|기타자본(?:구성요소|항목)?|자본조정|자본합계|자본의변동합계|(?:총)?장부금액(?:합계)?|장부가액"
    r"|취득원가|취득금액|취득가액|액면금액|액면가액|공정가치|금액|평가금액)(?:\([^()]*\))?")


def row_label_is_tailed_share_count(label: str | None, col_label: str | None) -> bool:
    """R508 - the last label segment is a share count behind a tail R300 / R302 do not read."""
    if not _R508_SHARE_COUNT_TAILS or not label:
        return False
    seg = re.sub(r"\s+", "", unicodedata.normalize("NFKC", label.split(">")[-1]))
    if _R508_UNIT_RE.search(seg):
        return True
    m = _R508_NAME_RE.search(seg)
    if not m or _R508_MONEY_TAIL_RE.search(m["tail"]):
        return False
    return not _R508_AMOUNT_COL_RE.fullmatch(re.sub(r"\s+", "", (col_label or "").split(">")[-1]))


# R302: a note ROW whose label ends in its own unit marker '(단위: 주)', '(단위: 원)', '(%)' ... is read in
# THAT unit, not in the table's declared unit (휴맥스 20260814001937: '유통주식수의 기초수량 (단위: 주)'
# 4,312,142 and '기초수량 적용일수 (일)' 91 sat in a 천원 table and were stored x1000).
_R302_ROW_OWN_UNIT = True
_ROW_UNIT_NON_MONEY_RE = re.compile(
    r"\(\s*단위\s*:?\s*(?:주|건|개|명|일|%|배|회)\s*\)\s*$|\(\s*(?:%|일)\s*\)\s*$")
_ROW_UNIT_WON_RE = re.compile(r"\(\s*단위\s*:?\s*원\s*\)\s*$")


# R436: a note ROW whose label is an EPS label (`기본주당이익`, `계속영업 보통주 희석주당손익(손실)`, `우선주 기본주당이익
# (단위:원/주)`, `기본주당이익(손실) 합계` ...) is printed in won per share even under a 천원/백만원 table declaration, so
# the table multiplier is not applied. The whole last label segment (whitespace removed) has to be an EPS label
# (fullmatch): `지배기업주주당기순이익` (a total), `2우선주당기순이익` / `보통주당기순이익` (= 우선주 + 당기순이익, a net
# income), `주당 배당금`, `주당이익 산정을 위한 가중평균...주식수`, `...주당이익 계산에 사용된 순이익` are not.
# The `주당` + (당|분|반)?기 + 순이익 forms (`기본주당기순이익`) only count right after 기본/희석, where no net income reading exists.
_R436_NOTE_EPS_ROWS = True
_EPS_ROW_RE = re.compile(
    r"[\d.\)]*(?:(?!계산|가중|주식수).)*?"
    r"(?:주당(?:(?:계속|중단)(?:영업|사업))?(?:조정|포괄)?(?:순)?(?:이익|손익|손실)"
    r"|(?<=기본|희석)주당당?(?:분|반)?기(?:순)?(?:이익|손익|손실))"
    r"(?:\(손실\))?(?:합계)?(?:-(?:보통주|우선주))?"
    r"(?:,(?:보통주외의참가적지분상품|보통주|우선주|구형우선주))?(?:\([^()]*\))*:?")


def row_label_is_eps(label: str | None) -> bool:
    """R436 — the last '>' segment of the row label is an EPS (주당이익) label, read in won per share."""
    if not _R436_NOTE_EPS_ROWS or not label:
        return False
    return bool(_EPS_ROW_RE.fullmatch(re.sub(r"\s+", "", label.split(">")[-1])))


# R447 (2026-12-26, 20250321001588 table 51): a row or column that prints its own unit behind its name - '1주당 발행금액(원)',
# '전환가액 (원/주)', '행사가격(단위:원)(*2)', column '전환가액 (단위:원)' - is read in THAT unit. R302 knew only a row label ending
# in exactly '(단위: 원)', so 17,800 won was stored as 17,800,000 under a 천원 table (14,502 cells, 4,442 filings). A bare '(원)' can
# also mean "in KRW" ('산업은행등(원)' beside '(USD)'), so without '단위' or '/주' the name has to be a price or an issue amount.
_R447_OWN_UNIT_MARK = True
_R447_TAIL = r"(?:\((?:\*+\d*|주\d*|주석\d*)(?:,(?:\*+\d*|주\d*))*\)|\*+\d*)*:?"
_R447_OWN_RE = re.compile(
    r"(?P<name>.+?)[(\[](?P<decl>단위[:;]?)?(?P<unit>원|천원|백만원)(?P<per>/1?주)?[)\]]" + _R447_TAIL)
_R447_NAME_RE = re.compile(
    r"주당|1주|행사|전환|교환|액면|권면|발행|자본금|자본잉여금|종가|주가|공정가치|내재가치|상환권가치|단가")
_R447_MULT = {"원": 1, "천원": 1_000, "백만원": 1_000_000}


def own_unit_multiplier(segment: str | None) -> int | None:
    """R447 - the multiplier a label segment declares for itself behind its name, None when it declares none.
    A segment that starts with '(단위' is the table's declaration and a long one is a sentence folded into the header."""
    if not _R447_OWN_UNIT_MARK or not segment:
        return None
    s = re.sub(r"\s+", "", segment)
    if len(s) > 40 or re.match(r"[(\[]?단위", s):
        return None
    m = _R447_OWN_RE.fullmatch(s)
    if not m or not re.search(r"[가-힣A-Za-z]{2}", m["name"]) or not (m["decl"] or m["per"] or _R447_NAME_RE.search(m["name"])):
        return None
    return _R447_MULT[m["unit"]]


# R448 (2026-12-26): a price of ONE share printed without any unit mark ('행사가격 | 5,313', '주당 액면가액 | 500') under a 천원/백만원
# table is in won when the table unit would make it absurd: over 1,000,000 won a share, a par value of 100~500 thousand won, a
# dividend of 10 thousand won or more a share. Unlike R447 this rests on the size, so it is narrow and has its own switch: totals
# that carry a price-like name (an exercise price in brackets '액면가액', an option on a whole stake, 전환가액 = the amount
# converted) and price-sensitivity rows ('주가>10% 상승') keep the table unit.
_R448_UNMARKED_SHARE_PRICE = True
_R448_NOTE = r"(?:\([^()]*\)|\*+\d*)*:?"
_R448_PRICE_RE = re.compile(
    r"(?:1?주당|1주의?)(?!이익|순이익|손익|손실|당?기|분기|반기|순손|계속|중단|경상).{0,14}?"
    r"(?:금액|가액|가격|가치|배당금|배당액|배당|시가|종가|원가|발행가|행사가|전환가|액면가|단가)" + _R448_NOTE
    + r"|(?:[가-힣()/·,\d]{0,12})?(?:행사|전환|교환)(?:가격|가액|가)" + _R448_NOTE
    + r"|(?:기준|기초자산|평가기준일|부여일|현재|보통주|가중평균|부여기준)?주가" + _R448_NOTE)
_R448_NOT_PRICE_RE = re.compile(
    r"주주당|우선주당기|보통주당기|외주가|이익|손익|순손실|주식수|위험|총액|합계|자산가액|비율|율$|변동성|차이|조정$|누적"
    r"|옵션|\(액면가액\)")
_R448_TOTAL_ROW_RE = re.compile(r"합계|소계|총계|^계$|청구|상환|장부금액")
_R448_SENSITIVITY_RE = re.compile(r"상승|하락|증가|감소|변동|[+±]|\d%")
_R448_PAR_RE = re.compile(r"액면|1주의?금액|주당금액")
_R448_PAR_VALUES = (100, 200, 250, 500)


def _is_share_price_name(segment: str) -> bool:
    return bool(_R448_PRICE_RE.fullmatch(segment)) and not _R448_NOT_PRICE_RE.search(segment)


def unmarked_share_price(row_label: str | None, col_label: str | None, printed, mult: int | None,
                         table_col_labels=()) -> bool:
    """R448 - True when the cell is the price of one share printed in won although the table declares `mult`."""
    if not _R448_UNMARKED_SHARE_PRICE or not mult or mult <= 1 or printed is None:
        return False
    row = re.sub(r"\s+", "", (row_label or "").split(">")[-1])
    col = re.sub(r"\s+", "", (col_label or "").split(">")[-1])
    name = row if _is_share_price_name(row) else col if _is_share_price_name(col) else None
    if name is None:
        return False
    if name is col and _R448_TOTAL_ROW_RE.search(re.sub(r"\s+", "", row_label or "")):
        return False
    if "주가" in name and (_R448_SENSITIVITY_RE.search(row) or _R448_SENSITIVITY_RE.search(col)):
        return False
    if name is row and name.startswith("주가") and mult >= 1_000_000:
        return False                       # securities / insurance market-risk tables: '주가 | 267,906' is an amount in 백만원
    p = abs(printed)
    if "가액" in name and "주당" not in name:                      # 전환가액 / 행사가액 also name the amount converted
        if p >= 100_000 or any(re.search(r"(?:전환|행사|교환)가격", re.sub(r"\s+", "", l or "")) for l in table_col_labels):
            return False
    if p >= 1_000_000:
        return False
    if p * mult > 1_000_000 and not (mult == 1_000 and p < 1_000):
        return True
    if mult != 1_000:
        return False
    return (bool(_R448_PAR_RE.search(name)) and p in _R448_PAR_VALUES) or ("배당" in name and p >= 10)


def row_label_own_unit(label: str | None) -> str | None:
    """'non_money' | 'won' | None, from the last '>' segment of the row label."""
    if not _R302_ROW_OWN_UNIT or not label:
        return None
    seg = label.split(">")[-1].strip()
    if _ROW_UNIT_NON_MONEY_RE.search(seg):
        return "non_money"
    if _ROW_UNIT_WON_RE.search(seg) or own_unit_multiplier(seg) == 1:       # R447
        return "won"
    return None


def column_is_money(col_label: str | None) -> bool:
    return any(_MONEY_COL_RE.search(seg) for seg in label_segments(col_label))


class ColumnUnits:
    """표 하나의 열별 단위 계획. `multiplier(col_idx)` 가 None 이면 value_won 을 비운다.

    사용 측 계약:
        cu = ColumnUnits.from_declaration(decl_text, col_labels)
        if not cu.table_loadable: return            # 데이터행 없는 표 등은 호출측 판단
        mult = cu.multiplier(col_idx)
        value_won = parse_amount(raw, mult) if mult is not None else None
        unit_source = cu.source(col_idx)
    """

    def __init__(self, tokens: list[str], col_labels: dict[int, str] | None,
                 inherited: bool = False):
        self.tokens = tokens
        self.raw_decl: str | None = None
        self.col_labels = col_labels or {}
        self.kind = classify_tokens(tokens)
        self.money_mult = first_money_multiplier(tokens)
        # 외화 단독 선언이면 (통화코드, 스케일). 그 외에는 None — 혼합 선언은 여기 안 온다.
        fx = first_fx(tokens) if self.kind == FX_ONLY else None
        self.currency: str | None = fx[0] if fx else None
        self.fx_mult: int | None = fx[1] if fx else None
        # 표 자신의 선언이 아니라 **앞선 선언 전용 표**에서 받아온 것인가(D1).
        # 값 판정 규칙은 같고, `unit_source` 만 'inherited' 로 표시해 계층3 이 구분하게 한다.
        self.inherited = inherited
        # R473: columns whose cells prove amounts although the header path says '이자율' (set by the note loader)
        self.amount_cols: frozenset[int] = frozenset()

    @classmethod
    def from_declaration(cls, decl_text: str | None,
                         col_labels: dict[int, str] | None = None,
                         inherited: bool = False) -> "ColumnUnits":
        tokens = detect_unit_tokens(decl_text) if decl_text else []
        obj = cls(tokens, col_labels, inherited=inherited)
        obj.raw_decl = (decl_text or "").strip()[:120] or None
        return obj

    @classmethod
    def from_tokens(cls, tokens: list[str],
                    col_labels: dict[int, str] | None = None) -> "ColumnUnits":
        return cls(tokens, col_labels)

    # ── 판정 ────────────────────────────────────────────────────────────
    def multiplier(self, col_idx: int) -> int | None:
        """그 열의 금액 배수. None = 금액 열이 아니거나 단위를 확정하지 못했다.

        ★ FX_ONLY 표에서 이 배수는 **표시통화 스케일**이다(USD=1, 천USD=1000). 원화 환산이
          아니므로 곱한 결과도 USD 금액이다 — 그 사실은 `source()` 가 'fx_declared' 로 알린다.
        """
        label = self.col_labels.get(col_idx)
        if self.kind in (NON_MONEY_ONLY, UNDECLARED):
            return None
        if column_is_non_money(label) and col_idx not in self.amount_cols:
            return None                      # ★오염 차단 — 선언이 금액단독이어도 여기서 막는다
        if self.kind == FX_ONLY:
            return self.fx_mult
        if self.kind == MONEY_ONLY:
            return self._column_multiplier(label)
        # 혼합 — 양의 근거(열 헤더가 금액)를 요구한다. 헤더가 침묵하면 확정 불가.
        return self._column_multiplier(label) if column_is_money(label) else None

    @staticmethod
    def _own_multiplier(label: str | None) -> int | None:
        """R447 - the unit printed behind a column name, the innermost header level first."""
        for seg in reversed((label or "").split(">")):
            own = own_unit_multiplier(seg)
            if own:
                return own
        return None

    def _column_multiplier(self, label: str | None) -> int | None:
        """R447 - the column's own unit beats the table's, except a LARGER unit under a 천원 declaration: the two prints contradict
        each other there and the table can be the right one (20170330000283: '(단위: 천원)' over '공정가치(단위: 백만원)' 4,969,146)."""
        own = self._own_multiplier(label)
        if own and self.money_mult and own > self.money_mult > 1:
            own = None
        return own or self.money_mult

    def source(self, col_idx: int) -> str:
        label = self.col_labels.get(col_idx)
        if self.kind == UNDECLARED:
            return SRC_UNDECLARED
        if self.kind == NON_MONEY_ONLY:
            return SRC_NON_MONEY
        if column_is_non_money(label) and col_idx not in self.amount_cols:
            return SRC_NON_MONEY
        if self.kind == FX_ONLY:
            return SRC_FX
        if self.kind == MONEY_ONLY:
            return SRC_INHERITED if self.inherited else SRC_DECLARED
        if not column_is_money(label):
            return SRC_UNDET
        return SRC_INHERITED if self.inherited else SRC_COL_MONEY

    def row_is_foreign_amount(self, row_label: str | None, col_idx: int) -> bool:
        """R514 - True when the row's own currency code, not the won unit of the mixed declaration, is the unit of this cell."""
        if not _R514_CURRENCY_CODE_ROWS or self.kind != MIXED:
            return False
        code = row_currency_code(row_label)
        if code is None:
            return False
        decl = " ".join(self.tokens).upper()         # the unit tokens, not the prose of a caption ('지급보증 USD 340,000')
        if not any(n in decl for n in _R514_NAMES.get(code, (code,))):
            return False
        if any(_R514_OTHER_READING_COL_RE.search(s) for lbl in self.col_labels.values() for s in label_segments(lbl)):
            return False
        segs = [re.sub(r"\s+", "", s) for s in label_segments(self.col_labels.get(col_idx))]
        return bool(segs and _R514_COL_RE.search(segs[-1]) and not any(_R514_NOT_COL_RE.search(s) for s in segs))

    def won_equivalent_unit(self, row_label: str | None, col_idx: int, raw: str | None) -> tuple[int, str] | None:
        """R497 - (multiplier, unit_source) of a cell in a currency column whose ROW says the amount is won, else None.
        A mixed declaration ('USD, 천원') has to name exactly one won unit. Cells printed with '.' or '%' stay as they are."""
        if self.kind not in (MONEY_ONLY, MIXED) or re.search(r"[.%％]", raw or ""):
            return None
        own = won_equivalent_row_unit(row_label)
        label = self.col_labels.get(col_idx)
        if own is None or not column_mark_is_currency_only(label):
            return None
        if self.kind == MIXED and len({m for t in self.tokens if (m := _money_multiplier(t)) is not None}) != 1:
            return None
        mult = self._column_multiplier(label)
        if own and own != mult:
            return None                      # the row and the table print different won units: not decided here
        if self.inherited:
            return mult, SRC_INHERITED
        return mult, SRC_DECLARED if self.kind == MONEY_ONLY else SRC_COL_MONEY

    @property
    def has_money_column(self) -> bool:
        """열 계획에 금액 열이 하나라도 있는가(열 헤더가 없으면 금액단독 선언 기준으로 판단)."""
        if self.kind in (MONEY_ONLY, FX_ONLY):
            return True
        if self.kind == MIXED:
            return any(self.multiplier(i) is not None for i in self.col_labels)
        return False
