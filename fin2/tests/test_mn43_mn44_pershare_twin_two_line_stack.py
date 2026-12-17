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


def test_mn45_all_dash_cells_do_not_reject_a_long_stack():
    # '현금및현금성자산&cr;정부보조금&cr;...' (11 lines) with '-&cr;-&cr;...' cells: those cells print no amount and are skipped
    n = 4
    row = ["&cr;".join(["현금", "정부보조금", "단기", "기타"]), "&cr;".join(["5,762,912,694", "-", "-", "(177,932,345)"]),
           "&cr;".join(["-"] * n), "&cr;".join(["-", "-", "252,972,000", "-"])]
    got = mn._stacked_lines(row, row[0])
    assert got is not None and len(got) == 4
    assert [c for c, _ in got[0][1]] == [1, 3]         # the all-dash cell (col 2) is skipped on every line
    assert got[2][1] == [(1, "-"), (3, "252,972,000")]


def test_mn46_exchange_rate_with_won_tail_is_read_as_the_rounded_integer():
    # '1,161.20원/1USD' (cleaned to '1,161.20원') is stored by the loader as the ROUND_HALF_UP integer 1161 (mn17)
    assert mn._DECIMAL_CELL.match(mn._RATE_TAIL.sub("", "1,161.20원/1USD")) is not None
    assert mn._RATE_TAIL.sub("", "1,161.20원/1USD") == "1,161.20"


def test_mn48_year_like_lines_do_not_reject_a_stack():
    # '1,936&cr;-' reads as no amount ('1,936' looks like a year) but the cell is part of the stack (대상홀딩스 20170331002711)
    row = ["설비자산&cr;(국고보조금)", "489,766&cr;(1,765)", "1,936&cr;-", "478,064&cr;(1,534)"]
    got = mn._stacked_lines(row, row[0])
    assert got is not None and [c for c, _ in got[1][1]] == [1, 2, 3]
    assert mn._stacked_lines(["a&cr;b", "x&cr;y"], "a&cr;b") is None              # words are no stack cell


def test_mn49_rate_lines_do_not_reject_a_stack():
    # '29.66 &cr;18.83 &cr; 51.51' (지분율 lines, no amount) is part of the three-line stack (원익 20150331000359)
    row = ["㈜ 원 익&cr;㈜ 원 익 큐 엔 씨&cr;기 타", "29,857,858 &cr;18,958,018 &cr;51,864,402 ", "29.66 &cr;18.83 &cr; 51.51 "]
    got = mn._stacked_lines(row, row[0])
    assert got is not None and len(got) == 3


def test_mn50_movement_table_keeps_the_current_period_rows():
    grid = [["전기말", "-"], ["기초", "1,989"], ["손상차손", "234"], ["당분기말", "2,225"]]
    assert mn._prior_block_rows(grid) == {0}
    grid2 = [["전기말", ""], ["자산", "1"], ["당기말", ""], ["자산", "2"]]
    assert mn._prior_block_rows(grid2) == {0, 1}


def test_mn51_marker_with_semicolon_starts_a_prior_block():
    grid = [["구 분", "장부금액"], ["당반기말;", ""], ["현금", "1,000"], ["전기말;", ""], ["현금", "2,313,333"], ["합계", "9"]]
    assert mn._prior_block_rows(grid) == {3, 4, 5}


def test_mn52_line_break_inside_marker_still_marks_a_prior_row():
    grid = [["구분", "합계"], ["당분기말", "1"], ["&cr;전기말", "2"], ["전&cr;기&cr;말", "3"]]
    assert mn._prior_block_rows(grid) == {2, 3}
