"""mn43 / mn44: note machine, source side.

mn44: a two-line stacked row whose second label line is a bracketed remark ('설비자산&cr;(국고보조금)' with cells
'389,140&cr;(1,322)') is read line by line, like the loader that stores two rows.
mn43: a DB cell equal to an amount the source side skipped as per-share (label of the LAST text cell holds '주당') is not
an extra cell ('전환권에 관한 사항: | 1주당 전환가격(주1) | 3,726원').
"""
from collections import Counter

from fin2.verification import machine_note as mn


def test_two_line_bracket_stack_is_read_per_line():
    row = ["설비자산&cr;(국고보조금)", "389,140&cr;(1,322)", "23,988&cr;(660)"]
    got = mn._stacked_lines(row, row[0])
    assert got is not None
    assert [g[0] for g in got] == ["설비자산", "(국고보조금)"]
    assert got[1][1] == [(1, "(1,322)"), (2, "(660)")]


def test_two_line_stack_without_bracket_is_left_alone_when_mn45_is_off():
    row = ["설비자산&cr;기타", "389,140&cr;1,322"]
    mn._MN45_TWO_LINE_ANY = False
    try:
        assert mn._stacked_lines(row, row[0]) is None       # mn44 only: the bracketed remark shape is a stacked pair
    finally:
        mn._MN45_TWO_LINE_ANY = True


def test_mn45_any_two_line_stack_is_read_per_line_and_dash_cells_are_skipped():
    # the loader splits any two-line stack (R304): '토지&cr;정부보조금' with '9,002,859&cr;(3,722,000)'; '-&cr;-' prints no amount
    row = ["토지&cr;정부보조금", "9,002,859&cr;(3,722,000)", "-&cr;-", "577,391&cr;-", "-"]
    got = mn._stacked_lines(row, row[0])
    assert [g[0] for g in got] == ["토지", "정부보조금"]
    assert got[0][1] == [(1, "9,002,859"), (3, "577,391")]
    assert got[1][1] == [(1, "(3,722,000)"), (3, "-")]
    assert mn._stacked_lines(["설비자산&cr;기타", "389,140&cr;1,322&cr;5"], "설비자산&cr;기타") is None   # line counts differ


def test_three_line_stack_unchanged():
    row = ["수익&cr;금융수익&cr;기타", "1,000&cr;2,000&cr;3,000"]
    assert len(mn._stacked_lines(row, row[0])) == 3


def test_switches_exist():
    assert mn._MN44_TWO_LINE_BRACKET is True
    assert mn._MN43_PERSHARE_TWIN is True
    assert Counter().get("x", 0) == 0
    assert mn.SrcTable(idx=1, basis="separate").pershare_valueset == Counter()
