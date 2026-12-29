"""mn91: the header collection of machine_note._prior_columns must not stop before the period column names."""
from fin2.verification import machine_note as mn


def test_rowspan_period_stub_row_is_a_header_row():
    # 대림통상 20200814002369: the '당기말' stub is copied down by rowspan into the column-header row
    grid = [["당기말", "할인된 매출채권", "할인된 매출채권"],
            ["당기말", "당반기말", "전기말"],
            ["자산의 장부금액", "179,500", "190,302"]]
    assert mn._prior_columns(grid) == {2}


def test_period_stub_header_under_unit_line():
    # 경남제약 20220516001657
    grid = [["(단위 : 천원)", "(단위 : 천원)", "(단위 : 천원)"],
            ["당기", "당분기", "전분기"],
            ["리스의 총 현금유출", "119,212", "113,801"]]
    assert mn._prior_columns(grid) == {2}


def test_full_width_title_number_does_not_end_the_header():
    # 광명전기 20151113000313
    grid = [["28,319,738,027", "28,319,738,027", "28,319,738,027"],
            ["구   분", "당분기말", "전기말"],
            ["법인세효과", "(109,333,724)", "(100,252,380)"]]
    assert mn._prior_columns(grid) == {2}


def test_marker_row_of_the_body_still_ends_the_header():
    # a period-word row whose other cells name no period stays a body marker row (mn50)
    grid = [["구분", "손익", "금액"],
            ["당기", "-", "-"],
            ["항목", "전기말", "참고"]]
    assert mn._prior_columns(grid) == set()
