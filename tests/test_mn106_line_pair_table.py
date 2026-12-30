"""mn106: an unpaired note table whose extra amounts are printed on stacked lines under their own names."""
from collections import Counter
from types import SimpleNamespace

from fin2.verification import machine_note as mn


def _db(amounts):
    return SimpleNamespace(basis="consolidated", amounts=amounts)


def _src(line_pairs, basis="consolidated"):
    return SimpleNamespace(basis=basis, line_pairs=Counter(line_pairs))


_AMOUNTS = [(3373840, "파생상품자산>매수권", "공정가치", 0, 0),
            (21514, "파생상품부채>전환권>기초자산 가격", "투입변수 값", 8, 4),
            (19166, "파생상품부채>전환권>행사가격", "투입변수 값", 11, 4)]
_PAIRS = {(21514, "기초자산가격"): 1, (19166, "행사가격"): 1}


def test_line_paired_amounts_accept_the_table():
    assert mn._all_amounts_line_paired(_db(_AMOUNTS), {3373840}, [_src(_PAIRS)])


def test_wrong_name_is_still_extra():
    assert not mn._all_amounts_line_paired(_db(_AMOUNTS), {3373840}, [_src({(21514, "행사가격"): 1, (19166, "행사가격"): 1})])


def test_printed_once_stored_twice_is_still_extra():
    assert not mn._all_amounts_line_paired(_db(_AMOUNTS + [_AMOUNTS[1]]), {3373840}, [_src(_PAIRS)])


def test_other_basis_does_not_count():
    assert not mn._all_amounts_line_paired(_db(_AMOUNTS), {3373840}, [_src(_PAIRS, "separate")])


def test_switch_off():
    old = mn._MN106_LINE_PAIR_TABLE
    mn._MN106_LINE_PAIR_TABLE = False
    try:
        assert not mn._all_amounts_line_paired(_db(_AMOUNTS), {3373840}, [_src(_PAIRS)])
    finally:
        mn._MN106_LINE_PAIR_TABLE = old
