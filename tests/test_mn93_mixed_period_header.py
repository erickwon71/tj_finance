"""mn93: the second row of a two-level header ('' | 전기말 | 당분기말 | ...) names columns, it opens no prior block."""
from fin2.verification import machine_note as mn


def test_mixed_period_header_row_is_no_marker():
    # 이마트 20190515000734 consolidated table 31 (own grid: the rowspan-covered label cell is blank)
    grid = [["구  분", "주식회사 신세계페이먼츠", "주식회사 스타필드하남", "", "주식회사 스타필드안성", ""],
            ["", "전기말", "당분기말", "전기말", "당분기말", "전기말"],
            ["유동자산", "48,719", "130,142", "141,024", "35,509", "10,568"]]
    assert mn._prior_block_rows(grid) == set()


def test_prior_only_header_row_stays_a_marker():
    grid = [["구분", "금액"],
            ["", "전기말", "전기"],
            ["유동자산", "48,719", "10,568"]]
    assert mn._prior_block_rows(grid) == {1, 2}


def test_mixed_row_below_amount_rows_is_not_covered():
    # below amount rows the row is left to the earlier rules (mn64 / mn89)
    grid = [["구분", "당기말", "전기말"],
            ["현금", "1,000", "900"],
            ["", "전기말", "당기말"],
            ["예금", "2,000", "1,900"]]
    assert not mn._is_mixed_period_header(grid, 2)
