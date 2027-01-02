"""R540: Gate B must not compare total assets with the prior year when the current cell is blank."""
from fin2.audit.face_audit import _LE_TOTAL_RE, _current_cell_blank


def test_blank_current_cell_is_seen():
    assert _current_cell_blank(["", "96,852,015,095"], ["103,271,137,575", "96,852,015,095"])


def test_printed_current_cell_is_not_blank():
    assert not _current_cell_blank(["103,271,137,575", "1"], ["103,271,137,575", "1"])


def test_two_tier_layout_compares_the_same_column():
    # both totals sit in the second (합계) column: the blank detail column proves nothing
    assert not _current_cell_blank(["", "500", "", "400"], ["", "500", "", "400"])


def test_nothing_printed_in_the_total_row():
    assert not _current_cell_blank(["", "400"], ["", ""])


def test_total_row_labels():
    assert all(_LE_TOTAL_RE.fullmatch(x) for x in ("자본과부채총계", "부채와자본총계", "부채및자본총계"))
    assert not _LE_TOTAL_RE.fullmatch("부채총계")
