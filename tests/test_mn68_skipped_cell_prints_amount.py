"""mn68: a DB cell the machine leaves out (value_raw bundle, 주당 row) answers a missing amount it prints."""
from types import SimpleNamespace

import pytest

from fin2.verification import machine_note as mn


def row(order, label, won=None, raw=None, adecimal=0, col=1):
    return SimpleNamespace(basis="separate", table_seq=1, row_order=order, label_raw=label, col_index=col,
                           col_label="당기", value_won=won, adecimal=adecimal, value_raw=raw)


FILL = [("가", 1111111), ("나", 2222222), ("다", 3333333)]


def missing(cells, amount, label):
    db = mn.tables_from_rows([row(i, n, v) for i, (n, v) in enumerate(FILL)] + cells)
    am = [(v, n, 1) for n, v in FILL] + [(amount, label, 1)]
    vals = tuple(a[0] for a in am)
    src = mn.SrcTable(basis="separate", idx=0, values=vals, amounts=am, alt_values=vals, alt_amounts=am,
                      valueset=mn.Counter(vals), labels=frozenset(n for _, n, _ in am))
    res = mn.compare(db, [src], True, None)
    return [f["src"] for f in res.findings if f["kind"] == "missing_cell"]


@pytest.mark.parametrize("raw,amount", [
    ("48,810,934주", 48810934), ("3,100,000 (제1공장)", 3100000), ("12,321(-)463,847", 12321),
    ("185,962,739 24,000,000 10,000,000 -", 185962739), ("-\n      243,151", -243151), ("1,151.00원1,161.00원", 1151)])
def test_bundled_raw_cell_is_not_missing(raw, amount):
    assert missing([row(9, "라", raw=raw)], amount, "라") == []


def test_outer_label_level_and_year_like_amount():
    assert missing([row(9, "파생상품부채>전환상환우선주", raw="24,050원국고채금리24.8%")], 24050, "파생상품부채") == []
    assert missing([row(9, "평균 매입가격", won=2056)], 2056, "평균매입가격") == []


def test_per_share_row_is_not_missing_but_a_scaled_price_is():
    assert missing([row(9, "주당보상원가", won=3764)], 3764, "주당보상원가") == []
    assert missing([row(9, "1주당 전환가격", won=26273000, adecimal=-3)], 26273, "1주당 전환가격") == [26273]


def test_real_miss_stays():
    assert missing([], 48810934, "라") == [48810934]
    bundle = "%s 24,000,000 10,000,000 -"
    assert missing([row(9, "라", raw=bundle % "48,810,934")], 48810935, "라") == [48810935]     # other digits
    assert missing([row(9, "라", raw=bundle % "148,810,934")], 48810934, "라") == [48810934]    # part of a longer number
    assert missing([row(9, "주당보상원가", won=3764)], -3764, "주당보상원가") == [-3764]   # sign lost
    assert missing([row(9, "행사가격", raw="1,151.00원1,161.00원")], 1151, "바닥면적") == [1151]     # small amount, other row


def test_one_cell_answers_once():
    s = [(("라",), {5000000, -5000000}, None)]
    assert mn._take_skipped(s, 5000000, "라") and not mn._take_skipped(s, 5000000, "라")
