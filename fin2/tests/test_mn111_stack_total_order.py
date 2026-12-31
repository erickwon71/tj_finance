"""mn111: a stored total printed beside a stacked cell is no missing cell just because the order differs
(동방아그로 20220516000956 separate table 60)."""
from fin2.verification import machine_note as mn


def _findings(total=1_189_821, line=24_422_400, label="합  계>USDJPYEUR"):
    return [
        {"kind": "missing_cell", "src": total, "label": "합계", "src_col": 3},
        {"kind": "value", "db": total, "src": line, "label": label, "src_label": "JPY"},
    ]


def _skipped():
    return [(("합계", "USDJPYEUR"), {24_422_400, -24_422_400, 30_480, -30_480}, None)]


def test_stored_total_and_stacked_line_are_both_cleared():
    assert mn._undisplace_stack_totals(_findings(), _skipped()) == []


def test_wrong_value_is_kept_when_the_other_amount_is_not_stored():
    findings = _findings(line=9_999_999)
    assert mn._undisplace_stack_totals(findings, _skipped()) == findings


def test_same_amount_in_another_row_is_kept():
    findings = _findings(label="매입채무>JPY")
    skipped = _skipped()
    assert mn._undisplace_stack_totals(findings, skipped) == findings
    assert 24_422_400 in skipped[0][1]      # nothing is used up by a rejected pair
