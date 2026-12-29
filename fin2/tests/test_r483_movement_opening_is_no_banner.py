"""R483 - the value-less '전기말' row that opens a current-period movement table is no prior banner."""
import pytest

from fin2.extract import note_scope as ns


def _rows(*items):
    return [(i, label, cells) for i, (label, cells) in enumerate(items)]


# 애경산업 20191114000566 consolidated table 8
_LEASE = _rows(("전기말", ["", ""]), ("기준서도입효과", ["190,751", "41,230,924"]), ("당기초", ["190,751", "41,230,924"]),
               ("증가", ["-", "613,020"]), ("당분기말", ["137,102", "39,627,557"]))


def test_opening_row_of_a_movement_table_is_named():
    assert ns.movement_opening_row(_LEASE) == 0


@pytest.mark.parametrize("rows", [
    # a real prior block: the current period opens its own block, so the current marker is not the last row
    _rows(("전기말", [""]), ("상품", ["1,000"]), ("당기말", [""]), ("상품", ["2,000"])),
    # '전기' can head a prior block
    _rows(("전기", [""]), ("상품", ["1,000"]), ("당기", ["2,000"])),
    # the opening row prints amounts: a balance row, not a banner
    _rows(("전기말", ["10"]), ("증가", ["1"]), ("당기말", ["11"])),
    # the closing row prints nothing: it is a banner itself
    _rows(("전기말", [""]), ("상품", ["1,000"]), ("당기말", [""])),
    # a third marker between them
    _rows(("전기말", [""]), ("증가", ["1"]), ("당기", [""]), ("당기말", ["11"])),
    _rows(("전기말", [""]), ("당기말", ["11"])),
])
def test_other_layouts_keep_the_banner(rows):
    assert ns.movement_opening_row(rows) is None


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R483_MOVEMENT_OPENING_IS_NO_BANNER", False)
    assert ns.movement_opening_row(_LEASE) is None
