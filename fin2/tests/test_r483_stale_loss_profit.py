"""R483 - a loss-only net income label printed over a profit is restored only on in-filing proof."""
from fin2.layer3 import combine


def _c(canon, value, label):
    signed = combine._loss_signed(canon, label, value)
    return {"value": signed, "loss_flipped": signed != value, "stage": "exact", "label_raw": label,
            "section_path": None, "table_seq": 0, "amended": False, "amended_by": None}


def _run(**rows):
    cands = {f"is.{k}": [_c(f"is.{k}", *v)] for k, v in rows.items()}
    confirmed, _ = combine._resolve(cands)
    combine._resolve_stale_loss_profit(cands, confirmed)
    combine._resolve_sign_identity(cands, confirmed)
    return confirmed


# 이스트소프트 2020FY consolidated (20210316000994), 백만원
EASTSOFT = dict(
    ebt=(8032, "법인세비용차감전손실"), tax_expense=(-891, "법인세수익"), net_income=(7141, "당기순손실"),
    oci=(228, "기타포괄손익"), total_comprehensive_income=(7369, "총포괄이익(손실)"))


def test_stale_labels_over_a_profit_are_restored():
    c = _run(**EASTSOFT)
    assert (c["is.ebt"], c["is.tax_expense"], c["is.net_income"]) == (8032, 891, 7141)


def test_switch_off_keeps_the_old_values(monkeypatch):
    monkeypatch.setattr(combine, "_R483_STALE_LOSS_PROFIT", False)
    assert _run(**EASTSOFT)["is.net_income"] == -7141


def test_attribution_sum_proves_the_profit():
    c = _run(ebt=(1523, "법인세비용차감전순이익(손실)"), tax_expense=(-15, "법인세비용(수익)"),
             net_income=(1538, "당기순손실"), controlling_ni=(1509, "지배기업의 소유주 귀속 순손익"),
             noncontrolling_ni=(29, "비지배지분 귀속 순손익"))
    assert c["is.net_income"] == 1538


def test_real_loss_printed_as_a_magnitude_stays_negative():
    # TCI label is loss-only too, so it proves nothing
    c = _run(ebt=(100, "법인세비용차감전순손실"), net_income=(100, "당기순손실"),
             oci=(10, "기타포괄손익"), total_comprehensive_income=(90, "총포괄손실"))
    assert c["is.net_income"] == -100


def test_neutral_total_proving_the_loss_stays_negative():
    c = _run(ebt=(100, "법인세비용차감전순손실"), net_income=(100, "당기순손실"),
             oci=(10, "기타포괄손익"), total_comprehensive_income=(-90, "총포괄손익"))
    assert c["is.net_income"] == -100


def test_zero_oci_is_no_proof():
    c = _run(ebt=(100, "법인세비용차감전순손실"), net_income=(100, "당기순손실"),
             oci=(0, "기타포괄손익"), total_comprehensive_income=(100, "총포괄손익"))
    assert c["is.net_income"] == -100


def test_no_evidence_stays_negative():
    assert _run(ebt=(100, "법인세비용차감전순손실"), net_income=(100, "당기순손실"))["is.net_income"] == -100


def test_ebt_that_cannot_close_leaves_everything():
    c = _run(ebt=(500, "법인세비용차감전순손실"), net_income=(100, "당기순손실"),
             oci=(10, "기타포괄손익"), total_comprehensive_income=(110, "총포괄손익"))
    assert c["is.net_income"] == -100


def test_inverted_sign_filing_is_left_alone():
    # 00587925 2012FY (백만원): the loss printed positive, the OCI gain negative under '손실(이익)'
    c = _run(ebt=(3004, "법인세비용차감전순손실"), tax_expense=(-284, "법인세비용(수익)"),
             net_income=(2720, "당기순손실"), oci=(-1007, "기타포괄손실(이익)"),
             total_comprehensive_income=(1713, "총포괄이익(손실)"))
    assert c["is.net_income"] == -2720


def _rows(*lines):
    return [{"statement": "IS", "table_seq": 0, "label_raw": label, "value_won": value, "is_cumulative": False}
            for label, value in lines]


def _run_rows(lines, **canon):
    cands = {f"is.{k}": [_c(f"is.{k}", *v)] for k, v in canon.items()}
    confirmed, _ = combine._resolve(cands)
    combine._resolve_stale_loss_profit(cands, confirmed, _rows(*lines))
    return confirmed


# 00365989 2006H1 (백만원): every label says loss, OI + non-operating = EBT only as a profit
ARITH = [("Ⅴ.영업손실", 6436), ("Ⅵ.영업외수익", 2038), ("Ⅶ.영업외비용", 2666), ("법인세비용차감전순손실", 5808),
         ("당기순손실", 5808)]
ARITH_CANON = dict(operating_income=(6436, "영업손실"), ebt=(5808, "법인세비용차감전순손실"),
                   net_income=(5808, "당기순손실"))


def test_arithmetic_proves_a_profit_and_repairs_operating_income():
    c = _run_rows(ARITH, **ARITH_CANON)
    assert (c["is.operating_income"], c["is.ebt"], c["is.net_income"]) == (6436, 5808, 5808)


def test_arithmetic_switch_off(monkeypatch):
    monkeypatch.setattr(combine, "_R483B_ARITHMETIC_PROOF", False)
    assert _run_rows(ARITH, **ARITH_CANON)["is.net_income"] == -5808


def test_arithmetic_leaves_a_real_loss():
    lines = [("영업손실", 100), ("영업외수익", 10), ("영업외비용", 30)]
    c = _run_rows(lines, operating_income=(100, "영업손실"), ebt=(120, "법인세비용차감전순손실"),
                  net_income=(120, "당기순손실"))
    assert (c["is.operating_income"], c["is.net_income"]) == (-100, -120)


def test_arithmetic_that_closes_both_ways_changes_nothing():
    # no non-operating amount: +-100 both close
    c = _run_rows([("영업손실", 100), ("영업외수익", 0)], ebt=(100, "법인세비용차감전순손실"),
                  net_income=(100, "당기순손실"))
    assert c["is.net_income"] == -100


def test_arithmetic_skips_inverted_sign_tables():
    c = _run_rows(ARITH + [("기타포괄손실(이익)", -5)], **ARITH_CANON)
    assert c["is.net_income"] == -5808


def test_a_net_parent_line_is_not_added_to_its_children():
    lines = [("영업이익(손실)", -10), ("금융순손익", 30), ("금융수익", 40), ("금융비용", 10)]
    c = _run_rows(lines, ebt=(20, "법인세비용차감전순이익(손실)"), net_income=(20, "당기순손실"))
    assert c["is.net_income"] == 20
