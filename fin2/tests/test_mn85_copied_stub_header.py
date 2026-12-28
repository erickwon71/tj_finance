"""mn85: stub cells spanning the header rows are copied down by the filled grid and must stay header cells."""
from fin2.verification import machine_note as mn

# 20181128000449 table 85
_GRID = [
    ["당분기", "회사명", "이자수익", "이자수익"],
    ["당분기", "회사명", "당분기", "전분기"],
    ["종속기업", "(주)아크베어즈", "14,435", "8,508"],
]


def test_copied_stub_header_keeps_reading_the_header():
    assert mn._prior_columns(_GRID) == {3}


def test_marker_row_under_the_header_still_ends_it():
    grid = [["구분", "내역", "금액"], ["당분기", "", ""], ["급여", "", "1,000"]]
    assert mn._prior_columns(grid) == set()
