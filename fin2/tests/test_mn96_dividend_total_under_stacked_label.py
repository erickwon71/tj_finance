"""mn96 - a stored dividend total under a stacked label that also names the dividend per share clears its source cell."""
from types import SimpleNamespace

from fin2.verification import machine_note as mn

STACK = ("Ⅳ. 이익잉여금 처분액     이익준비금     배당금          현금배당          "
         "주당배당금(률) :     보통주 : 당기 1,000원(20%)   전기 1,900원(38%)")


def _row(label, value_won, col_index=1, adecimal=-6):
    return SimpleNamespace(basis="separate", table_seq=98, row_order=3, label_raw=label, col_index=col_index,
                           col_label="제 76(당) 기", value_won=value_won, adecimal=adecimal, value_raw="")


def _skipped(rows):
    # a second, ordinary row keeps the table (a table with no compared amount is dropped)
    other = _row("Ⅲ. 합계", 2_734_777_000_000, col_index=0)
    other.row_order = 2
    return mn.tables_from_rows([other] + rows)[0].skipped


def test_dividend_total_prints_its_number_with_sign():
    ((_, amounts, _),) = _skipped([_row(STACK, -514_208_000, adecimal=-3)])
    assert amounts == {-514_208}


def test_per_share_rows_print_nothing():
    for row in (_row(STACK, 1_000, adecimal=0), _row(STACK, 3_000_000, adecimal=-3),
                _row("주당배당금", 200_000_000), _row("주당순이익", 200_000_000)):
        amounts = _skipped([row])[0][1]
        assert 200 not in amounts and 3_000 not in amounts
