"""mn92: row shapes the loader drops as prior period (R411-c / R417) must be prior on the machine side too."""
from fin2.verification import machine_note as mn


def test_balance_rows_with_share_counts_and_footnote_mark():
    # 링크제니시스 20180828000085
    grid = [["구분", "주식수", "금액", "비 고"],
            ["2017.01.01(전기초)", "514,750주", "2,831,220", "(주1)"],
            ["2017.06.30(전반기말)", "514,750", "2,831,220", ""],
            ["2018.01.01(당기초)", "514,750", "2,831,220", ""],
            ["2018.02.02", "(300,000)", "(1,650,055)", "자기주식처분"],
            ["2018.06.30(당반기말)", "214,750", "1,181,165", ""]]
    assert mn._prior_block_rows(grid) == {1, 2}


def test_prior_end_balance_inside_a_banner_span():
    # 셀트리온제약 20160513005093
    grid = [["구 분", "일자", "주식수"],
            ["전기", "", ""],
            ["당기초", "2015-01-01", "18,889,760"],
            ["당기말", "2015-12-31", "20,858,172"],
            ["당기", "", ""],
            ["당기초", "2016-01-01", "20,858,172"],
            ["당분기말", "2016-03-31", "25,120,912"]]
    assert mn._prior_block_rows(grid) == {1, 2, 3}


def test_prior_opening_sub_heading_runs_to_the_end():
    # 셀리드 20230811001735
    grid = [["구  분", "콜옵션 미 구분 시", "콜옵션 구분 시"],
            ["전환사채", "15,703,209,458", "10,260,866,532"],
            ["전기초 결손금에 미치는 영향", "", ""],
            ["이자비용", "(519,328,016)", "(1,110,523,532)"]]
    assert mn._prior_block_rows(grid) == {2, 3}


def test_current_sub_heading_ends_a_prior_span():
    grid = [["구분", "개발비"],
            ["전기", ""],
            ["취득", "1,405,280"],
            ["당기\n변동액", ""],
            ["취득", "1,558,116"]]
    assert 4 not in mn._prior_block_rows(grid)


def test_stacked_prior_end_row_below_stacked_current_row():
    # 삼영이엔씨 20160330001248
    grid = [["구 분", "회원권"],
            ["당기말&cr;취득&cr;매각", "359,583&cr;-&cr;(57,068)"],
            ["전기말&cr;취득&cr;기타증감", "416,651&cr;-&cr;-"]]
    assert mn._prior_block_rows(grid) == {2}


def test_wrapped_label_with_one_line_values_is_no_stacked_prior_row():
    # mn105, 서연이화 20190401004335 table 65: the line break only wraps the label, the loader keeps the row
    grid = [["구분", "1년미만", "합     계"],
            ["당기말 &cr;확정급여채무", "3,080,627,894", "52,846,359,998"],
            ["전기말&cr;확정급여채무", "696,821,792", "48,092,691,752"]]
    assert mn._prior_block_rows(grid) == set()
