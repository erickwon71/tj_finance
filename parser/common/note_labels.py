"""계층3 ④라벨 정규화 — 주석 표의 행 라벨 → canonical 계정.

첫 라벨군은 D&A(감가상각비·무형자산상각비). 계층2 는 라벨을 원문 그대로 싣기 때문에
(`label_raw`) 표기 변종을 여기서 흡수한다.

실측 변종 (2026-07-28)
---------------------
감가상각:  `감가상각비` · `감가상각비에 대한 조정` · `감가상각비, 유형자산` ·
           `감가상각비, 사용권자산` · `유형자산감가상각비` · `감가상각`
무형상각:  `무형자산상각비` · `무형자산상각` · `무형자산감가상각비`
결합:      **`감가상각,무형자산상각`** — dep+amort 가 한 줄에 합쳐진 형태(GST 등).
           기존 `note_extractor._DA_ACCOUNT_PATTERNS` 는 이걸 amortization 으로 **오분류**한다.

★ 반드시 배제해야 하는 함정 (전부 실측에서 마주친 것)
-----------------------------------------------------
· `감가상각누계액`  — 유형자산 주석의 **잔액**(BS 항목). 비용이 아니다. 그냥 '감가상각' 을
                      매칭하면 그대로 딸려온다.
· `상각후원가`      — 금융자산 측정기준('상각후원가측정금융자산'). 상각비와 무관.
· `대손상각비`      — 채권 손상차손. D&A 아님.
· `감가상각방법/률/내용연수` — 정책 서술.

사용권자산 처리
--------------
`감가상각비, 사용권자산` 은 유형자산 감가상각과 **별도 행으로 분리**되는 경우가 많아
D&A 합계를 낼 때 **합산**해야 한다. 그래서 별도 버킷(DEPRECIATION_ROU)으로 분류하되
`is_depreciation()` 은 True 를 돌려준다.
"""
from __future__ import annotations

import re
from typing import Optional

# ★이름은 기존 표준화 규칙(fin2/standardize/rules.py 의 _DEP_CANON/_AMORT_CANON/
#   _DA_TOTAL_CANON)이 이미 기대하는 canonical 어휘에 맞춘다. 새 이름을 만들면
#   rule_additive_da 가 못 알아본다.
DEPRECIATION = "note.depreciation"          # 유형자산 등 감가상각비
DEPRECIATION_ROU = "note.rou_depreciation"  # 사용권자산 감가상각비(합산 대상)
AMORTIZATION = "note.amortization"          # 무형자산상각비
DA_COMBINED = "note.da_total"               # 감가상각+무형자산상각 결합 = D&A 합계 그 자체

# 라벨에 이 중 하나라도 있으면 D&A 후보에서 제외한다.
_EXCLUDE = (
    "누계액",        # 감가상각누계액 = 잔액
    "상각후원가",    # 금융자산 측정기준
    "대손상각",      # 채권 손상
    "손상차손",
    "방법",
    "내용연수",
    "상각률",
    "충당금",
)


def _norm(label: str) -> str:
    """비교용 정규형 — 공백 제거, 구분자 통일."""
    s = (label or "")
    s = s.replace("ㆍ", ",").replace("·", ",").replace("／", "/")
    return re.sub(r"\s+", "", s)


# R454-b (2026-12-27): one line that holds the plain depreciation AND the right-of-use part ('감가상각비 및 사용권자산 상각비',
# '감가상각비(사용권자산상각비 포함)', '유무형자산, 사용권자산 상각비') is not a right-of-use line. Read as one, the result counted as
# incomplete (R231) and lost to a sum of asset notes. Cash-flow note only: in the SG&A note the same words are only the SG&A share, and
# calling that complete would beat the asset notes that hold the whole amount (00125521 2022 Q1: 1.2B instead of 30.2B).
_R454_MIXED_ROU = True
_ROU_WORD = r"(?:사용권|리스자산)"
_BOTH_ASSETS = re.compile(r"유[,./]?무형(?!리스)")
_DEP_AND_ROU = re.compile(rf"^(?:감가상각비?|유형자산)(?:및|와|,|/)[^>()]*{_ROU_WORD}[^>()]*상각")
_DEP_INCL_ROU = re.compile(rf"^(?:[^>()]*감가상각비?[^>()]*|상각,유형자산)\((?:[^()]*{_ROU_WORD}[^()]*포함|유형자산[^()]*{_ROU_WORD}[^()]*)\)")


def _rou_bucket(s: str) -> str:
    seg = s.split(">")[-1]
    if not _R454_MIXED_ROU:
        return DEPRECIATION_ROU
    if _BOTH_ASSETS.search(seg):
        return DA_COMBINED
    m = _DEP_INCL_ROU.match(seg)
    if (m and not re.search(_ROU_WORD, seg.split("(")[0])) or _DEP_AND_ROU.match(seg):
        return DA_COMBINED if "무형자산" in seg else DEPRECIATION
    return DEPRECIATION_ROU


def classify_da_label(label: str, mixed_rou: bool = False) -> Optional[str]:
    """행 라벨 → D&A canonical 버킷. D&A 가 아니면 None.

    순서가 중요하다: 결합 표기 → 사용권 → 무형 → 유형.
    mixed_rou=True (cash-flow note only, R454-b): a line holding plain and right-of-use depreciation is not a right-of-use line.
    """
    s = _norm(label)
    if not s or any(x in s for x in _EXCLUDE):
        return None

    has_dep = "감가상각" in s
    has_amort = ("무형자산상각" in s) or ("무형자산감가상각" in s)
    # ★'감가' 없이 '<자산종류>상각비' 로만 쓰는 기업이 많다(실측: 사용권자산상각비 ·
    #   투자부동산상각비). '감가상각' 만 찾으면 통째로 누락된다 — 원문 대조로 확인한 결함.
    has_amortize = "상각" in s

    # ① 한 줄에 둘 다 — '감가상각,무형자산상각'
    if has_dep and has_amort and "무형자산감가상각" not in s:
        return DA_COMBINED
    # ② 무형자산 상각 (무형자산감가상각비 포함 — 표기만 '감가상각'일 뿐 무형이다)
    if has_amort:
        return AMORTIZATION
    # ③ 사용권자산/리스자산 — '감가상각비,사용권자산' · '사용권자산상각비' · '리스자산상각비'.
    #    리스자산은 사용권자산의 다른 표기다(실측). 합산 대상.
    if has_amortize and ("사용권" in s or "리스자산" in s):
        return _rou_bucket(s) if mixed_rou else DEPRECIATION_ROU
    # ④ 투자부동산 상각 — 유형자산 성격의 감가상각.
    #   R231(2026-10-11): '유형자산상각비' 도 감가상각이다(실측 애경산업 2025H1 20250813000751
    #   현금흐름 주석 '유형자산상각비' 6,537,320,000 — 놓치면 사용권자산 행만으로 D&A 가 된다).
    if has_amortize and ("투자부동산" in s or "유형자산" in s):
        return DEPRECIATION
    # ⑤ 그 외 감가상각
    if has_dep:
        return DEPRECIATION
    # ⑥ '무형자산상각비' 없이 '무형…상각' 으로 쓰는 소수 표기
    if "무형" in s and has_amortize:
        return AMORTIZATION
    return None


# R542 (2027-01-02, user approved): a line that IS the grant offset ('정부보조금의 감가상각비 차감', '정부보조금과 무형자산상각비 상계') is not
# the depreciation of the period. A net line that only mentions the grant ('감가상각비(정부보조금 포함)', '상각(정부보조금 상계후)') is.
_R542_GRANT_OFFSET = True
_GRANT_OFFSET = re.compile(r"^(?:정부|국고)보조금.*상각.*(?:상계|차감)")


def is_grant_offset(label: Optional[str]) -> bool:
    """True when the row's own name (last '>' segment) is the offset of a government grant against depreciation."""
    return _R542_GRANT_OFFSET and bool(_GRANT_OFFSET.match(_norm(label or "").split(">")[-1]))


# R542-b (2027-01-02, user approved): the part of the depreciation moved into an asset or another cost ('감가상각비의 개발비 대체',
# '유형자산 감가상각비 중 게임매출원가 대체액') is a share of it, printed in the non-cash table. Words in brackets do not count.
_R542B_TRANSFER = True
_TRANSFER = re.compile(r"상각.*대체")


def is_da_transfer(label: Optional[str]) -> bool:
    """True when the row is depreciation transferred elsewhere, not the depreciation of the period."""
    return _R542B_TRANSFER and bool(_TRANSFER.search(re.sub(r"\([^()]*\)", "", _norm(label or "").split(">")[-1])))


def is_depreciation(bucket: Optional[str]) -> bool:
    """D&A 합계에서 감가상각 쪽으로 합산할 버킷인가(사용권 포함)."""
    return bucket in (DEPRECIATION, DEPRECIATION_ROU)


def is_amortization(bucket: Optional[str]) -> bool:
    return bucket == AMORTIZATION


# ── R369 (2026-11-21): one-off non-operating items — tj_asset request #7 ─────────────────────────
# Five total accounts (user-confirmed list). Amounts are positive for gains and losses alike.
# Financial-asset disposal gain/loss is deliberately NOT included (trading in nature, user decision).
IMPAIRMENT_LOSS = "is.impairment_loss"
IMPAIRMENT_REVERSAL = "is.impairment_reversal"
DISPOSAL_GAIN = "is.disposal_gain"
DISPOSAL_LOSS = "is.disposal_loss"
DEBT_FORGIVENESS_GAIN = "is.debt_forgiveness_gain"
ONEOFF_ACCOUNTS = (IMPAIRMENT_LOSS, IMPAIRMENT_REVERSAL, DISPOSAL_GAIN, DISPOSAL_LOSS,
                   DEBT_FORGIVENESS_GAIN)

# Recurring operating costs and financial-asset lines that share the words but are not one-offs.
_ONEOFF_NOT_ASSET = (
    "금융", "채권", "대여금", "미수", "대손", "신용", "상각후원가", "공정가치", "당기손익",
    "기타포괄", "파생", "단기매매", "유가증권", "지분증권", "채무증권", "재고", "매출", "누계",
    "충당", "보증", "계약자산", "평가",
)
# A plain '투자자산' may be financial: kept only when it names a subsidiary / associate / JV.
_ONEOFF_INVEST_OK = ("종속", "관계", "공동", "투자부동산", "투자주식")
_ONEOFF_ASSET_WORDS = ("유형", "무형", "투자부동산", "부동산", "사용권", "종속", "관계", "공동",
                       "매각예정", "영업권", "자산", "사업", "토지", "건물", "기계", "투자주식")
_ONEOFF_NET_LABEL = re.compile(r"\((환입|손실|이익|수익|차손|차익|손상차손|처분이익)\)|환입\)")
_ONEOFF_NOTE_REF = re.compile(r"\(주[^)]*\)|\[주[^\]]*\]")


def classify_oneoff_label(label_raw: Optional[str], strict: bool = False,
                          fin_note: bool = False) -> Optional[str]:
    """Row label → one of ONEOFF_ACCOUNTS, or None.

    Matching uses the last '>' segment (the parent group name is not part of the item). A net label
    that merges gain and loss ('손상차손(환입)', '처분이익(손실)') cannot be split into the two
    accounts, so it maps to nothing. `strict` (body income statement) and `fin_note` (a 금융수익/
    금융비용 note, where an unnamed '처분이익' is usually a financial asset) both require the line
    to name a non-financial asset.
    """
    if not label_raw:
        return None
    seg = _ONEOFF_NOTE_REF.sub("", str(label_raw)).split(">")[-1]
    s = re.sub(r"\s+", "", seg)
    if not s:
        return None
    if _ONEOFF_NET_LABEL.search(s):
        return None
    if re.search(r"채무(면제|탕감|조정)", s) and re.search(r"(이익|수익)$", s):
        return DEBT_FORGIVENESS_GAIN
    is_impair = re.search(r"(손상|감액)", s) is not None
    is_disposal = "처분" in s
    if not (is_impair or is_disposal):
        return None
    if any(w in s for w in _ONEOFF_NOT_ASSET):
        return None
    if "투자자산" in s and not any(w in s for w in _ONEOFF_INVEST_OK):
        return None
    if is_impair:
        if "환입" in s:
            return IMPAIRMENT_REVERSAL
        if re.search(r"(차손|손실|비용|손상|감액)(액)?$", s):
            return IMPAIRMENT_LOSS
        return None
    named = any(w in s for w in _ONEOFF_ASSET_WORDS)
    if (strict or fin_note) and not named:
        return None
    if re.search(r"처분(이익|수익|차익)(액)?$", s):
        return DISPOSAL_GAIN
    if re.search(r"처분(손실|차손)(액)?$", s):
        return DISPOSAL_LOSS
    return None
