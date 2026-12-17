"""R411 - notes load the current period only and skip accounting-policy notes."""
from pathlib import Path
from types import SimpleNamespace

import pytest

import fin2.extract.note_scope as ns
from fin2.extract.fx_amounts import ReportLineList

RAW = Path(__file__).resolve().parent.parent / "raw_report" / "KOSPI"


def _l(col_label=None, section_path=None, statement="note", basis="consolidated", seq=1, col=0):
    return SimpleNamespace(statement=statement, col_label=col_label, section_path=section_path,
                           basis=basis, table_seq=seq, col_index=col)


@pytest.mark.parametrize("label,prior", [
    ("전기", True), ("전 기 말", True), ("(단위: 천원)>전분기", True), ("전반기>누적", True),
    ("전 기 말>장 부 금 액>금융자산", True),
    ("당기", False), ("당분기>누적", False), ("당기>전기대비", False),
    ("전기요금", False), ("전기말장부금액", True), ("(단위:천원)>전기말장부금액><시장성 없는 주식>", True),
    ("전 기장부 금액", True), ("당분기말장부금액>전기말장부금액", False), ("당기말장부금액", False),
    ("전기료", False), ("전기차", False), ("유형자산>건물", False), ("합계", False), (None, False), ("", False),
])
def test_prior_period_label(label, prior):
    assert ns.is_prior_period_label(label) is prior


@pytest.mark.parametrize("title,policy", [
    ("2. 중요한 회계정책", True), ("2. 중요한 회계정책 : 2.1 재무제표 작성기준", True),
    ("2. 회계정책의 변경", True), ("2. 재무제표 작성기준 및 중요한 회계정책", True),
    ("3. 유의적인 회계정책", True), ("3. 중요한 회계처리방침", True),
    ("2. 연결재무제표 작성기준 및 중요한 회계정책", True),
    ("1. 일반사항", False), ("3. 중요한 회계추정 및 가정", False),
    ("12. 유형자산", False), ("30. 비용의 성격별 분류", False),
    ("5. 공정가치의 결정 : 연결실체가 정한 회계정책 및 공시사항에", False),
    ("5. 재무제표 주석", False), (None, False), ("", False),
])
def test_policy_title(title, policy):
    assert ns.is_accounting_policy_title(title) is policy


def test_filter_keeps_body_and_untitled_notes():
    body = _l("전기", statement="BS")
    untitled = _l("합계", section_path=None)
    prior = _l("전기말", "12. 유형자산")
    cur = _l("당기말", "12. 유형자산")
    pol = _l("합계", "2. 중요한 회계정책")
    assert ns.filter_note_lines([body, untitled, prior, cur, pol]) == [body, untitled, cur]


def test_scope_extracted_lines_cuts_fx_with_its_column_and_table():
    lines = ReportLineList([
        _l("당기", "5. 외화", seq=1, col=0), _l("전기", "5. 외화", seq=1, col=1),
        _l("합계", "2. 중요한 회계정책", seq=2, col=0), _l("당기", "6. 차입금", seq=3, col=0),
    ])
    lines.note_fx.extend([
        SimpleNamespace(basis="consolidated", table_seq=1, col_index=0),     # current: kept
        SimpleNamespace(basis="consolidated", table_seq=1, col_index=1),     # prior column: cut
        SimpleNamespace(basis="consolidated", table_seq=2, col_index=0),     # policy table: cut
        SimpleNamespace(basis="consolidated", table_seq=3, col_index=0),     # kept
    ])
    assert ns.scope_extracted_lines(lines) == 2
    assert [(l.table_seq, l.col_index) for l in lines] == [(1, 0), (3, 0)]
    assert [(f.table_seq, f.col_index) for f in lines.note_fx] == [(1, 0), (3, 0)]
    assert isinstance(lines, ReportLineList)


def test_switch_off_keeps_everything(monkeypatch):
    monkeypatch.setattr(ns, "_R411_NOTE_SCOPE", False)
    lines = ReportLineList([_l("전기", "2. 중요한 회계정책")])
    assert ns.scope_extracted_lines(lines) == 0 and len(lines) == 1
    assert ns.filter_note_lines(lines) == list(lines)


def test_real_filing_no_prior_column_left_and_body_unchanged(monkeypatch):
    from fin2.extract.report_lines import extract_report_lines
    hits = list(RAW.glob("00100939_*/annual/2024/20250318001036.xml"))   # glob: folder name NFC/NFD safe
    if not hits:
        pytest.skip("raw report not available")
    f = hits[0]
    kw = dict(rcept_no="20250318001036", corp_code="00100939", report_fiscal_year=2024,
              report_fiscal_period="FY", include_notes=True)
    on = extract_report_lines(f, **kw)
    monkeypatch.setattr(ns, "_R411_NOTE_SCOPE", False)
    off = extract_report_lines(f, **kw)
    body = lambda ls: [(l.statement, l.basis, l.label_raw, l.col_index, l.value_won) for l in ls if l.statement != "note"]
    assert body(on) == body(off)
    n_on = sum(l.statement == "note" for l in on)
    n_off = sum(l.statement == "note" for l in off)
    assert 0 < n_on < n_off
    assert not any(l.statement == "note" and ns.is_prior_period_label(l.col_label) for l in on)


# R411-b (2026-12-05): prior-period words glued to the word naming the column, and 전전기
@pytest.mark.parametrize("label,prior", [
    ("전전기", True), ("전전기말", True), ("전전기 장부금액", True),
    ("(단위:천원)>전기 반기>3개월", True), ("평가충당금>전기누계", True), ("전기중간기간>누적", True),
    ("전기순손익", True), ("전기순이익", True), ("전반기순손익", True), ("전분기매출액", True),
    ("전 기 지분법평가>지분법손익", True), ("전기 요약재무정보 (*)>계속영업손익", True),
    ("전 기 처분확정일 : 2022년 3월 22일", True), ("전기 및 전기말", True), ("전분기 및 전분기말", True),
    ("전기포괄손익", True),
    # not a period: the word after 전기 decides
    ("전기이월", False), ("전기통신설비", False), ("전기전자", False), ("전기공사공제조합", False),
    ("전기차/ESS>국내", False), ("전기요금", False), ("전기오류수정", False), ("전기확정>1.미래차감할 일시적차이", False),
    ("전기조정", False), ("전기매출액", False), ("전전기까지의인식총액", False),
    # the first period word of the path wins: a combined header starting with the current period stays
    ("당기말 및 전기말", False), ("당반기말 및 전기말", False),
])
def test_r411b_prior_period_words(label, prior):
    assert ns.is_prior_period_label(label) is prior


# R411-e: '당기손익...' is the FVTPL / profit-or-loss category, not the current period
def test_r411e_profit_or_loss_category_is_not_the_current_period():
    from fin2.extract.note_scope import period_rank
    assert period_rank("당기손익으로 인식 :>(단위:천원)>확정급여채무>전반기") == 1
    assert period_rank("당기 손익으로 인식되는 금액 :>x>전 기") == 1
    assert period_rank("당기손익-공정가치 금융자산>(단위)>전기") == 1
    assert period_rank("당기손익공정가치측정금융자산:>전기말") == 1
    assert period_rank("당기손익으로 인식:>당기") == 0
    assert period_rank("당기손익>전기손익") == 0


# R411-f: '전기처리확정일' (prior-year date of appropriation) is a prior-period column header
def test_r411f_prior_appropriation_date_header_is_prior():
    from fin2.extract.note_scope import period_rank
    assert period_rank("전기처리확정일: 2018년 3월 30일") == 1
    assert period_rank("전기 처리확정일") == 1
    assert period_rank("당기 처 리예정일: 2019년 3월 29일") != 1   # current column stays loaded
    assert period_rank("전기이월미처분이익잉여금") is None


# R411-g: more prior-period words glued to a content word
def test_r411g_prior_glued_content_words():
    from fin2.extract.note_scope import period_rank
    for lab in ["전기처분일 2020년 3월 26일", "전 기처리확정일:2020년3월25일", "전기분양수익(*1)", "전기분양수익 (*)",
                "전기 손상차손누계액", "전반기순손실", "전분기순손실"]:
        assert period_rank(lab) == 1, lab
    for lab in ["(단위: 천원)>이자수익/비용(*)>누적", "12개월기대신용손실", "당기분양수익", "전기요금", "전기이월결손금"]:
        assert period_rank(lab) != 1, lab


# R411-h: FVTPL / OCI-reclassification category words are no current-period word; 계약수익 glued to a prior quarter
def test_r411h_category_words_and_contract_revenue():
    from fin2.extract.note_scope import period_rank
    for lab in ["당기손익_공정가치금융자산>(단위 : 원)>전기말>상각후원가금융자산",
                "당기손익 재분류 미대상>(단위:원)>전분기>세전금액",
                "당반기 손익으로 인식되는 금액 :>전반기",
                "전반기계약수익(주1)", "전분기계약수익(주1)"]:
        assert period_rank(lab) == 1, lab
    for lab in ["당기손익>당기", "당반기손익으로 인식:>당반기", "당기말 금융자산>합 계", "당기손익_공정가치금융자산>당기말", "계약수익"]:
        assert period_rank(lab) != 1, lab


def test_r411h_prior_year_contract_revenue():
    from fin2.extract.note_scope import period_rank
    assert period_rank("전기계약수익(주1)") == 1
    assert period_rank("당기계약수익") != 1


# R411-i: profit-or-loss category lead + exact prior word later; more glued content words
def test_r411i_category_lead_then_prior_word():
    from fin2.extract.note_scope import period_rank
    for lab in ["당기손익>전 기", "당기손익인금융부채>전기", "(단위: 천원)>당기손익에 대한 영향>전기말",
                "당기: 250원 (50%)>(단위: 원)>전기", "당기말 비용으로 인식 :>(단위 : 원)>전기말", "당기손익>전분기>토지"]:
        assert period_rank(lab) == 1, lab
    # an exact period lead (swallowed body banner) or a current-changes lead stays current
    for lab in ["당분기말>합계>전기말", "당분기>차량운반구>전기말", "당기 변동액>(단위: 천원)>기계장치>전기초:",
                "전기말/당기초:>(단위: 천원)>합계>전기초:", "당기손익>전기손익", "당기손익"]:
        assert period_rank(lab) != 1, lab


def test_r411i_glued_content_words():
    from fin2.extract.note_scope import period_rank
    for lab in ["전반기재작성 전 금액", "전분기재작성 후 금액", "(단위: 원)>전기단기매매증권", "(단위: 천원)>전기지급액(주1)",
                "(단위: 천원)>전기 이자비용", "전반기공사수익", "전분기공사수익", "전 기계속영업(주1)",
                "(단위: 백만원)>전기미반영손익", "전분기투자금액", "전분기당기순이익"]:
        assert period_rank(lab) == 1, lab
    assert period_rank("전기공사수익") is None      # 전기공사 = electric works, not the prior period
    assert period_rank("당기순이익") is None


def test_r411j_prior_share_count_columns():
    # R411-j: '전분기주식수' / '전반기주식수' / '전기주식수' are the prior period's share-count columns
    for c in ("전분기주식수>당분기 중 보통주 발행", "전반기주식수>당반기 중 보통주 발행", "전기주식수"):
        assert ns.period_rank(c) == 1
    assert ns.period_rank("당반기주식수>당반기 중 보통주 발행") is None
    assert ns.period_rank("전기소멸수량") is None            # '소멸수량' is not a prior-period column word


def test_r421_movement_table_opening_marker_keeps_the_current_movement_rows():
    # 대손충당금 변동내역: 전기말 / 기초 / 손상차손 / 당분기말 - the rows between are current-period movements
    class L:
        statement = "note"
        def __init__(s, t, r, label): s.basis, s.table_seq, s.row_order, s.label_raw = "consolidated", t, r, label
    rows = [L(1, 0, "전기말"), L(1, 1, "기초"), L(1, 2, "손상차손"), L(1, 3, "당분기말")]
    assert ns.prior_row_block_keys(rows, marks=()) == {("consolidated", 1, 0)}
    # a prior block with items under it and a current block after it is unchanged
    rows2 = [L(2, 0, "전기말"), L(2, 1, "자산"), L(2, 2, "당기말"), L(2, 3, "자산")]
    assert ns.prior_row_block_keys(rows2, marks=()) == {("consolidated", 2, 0), ("consolidated", 2, 1)}
