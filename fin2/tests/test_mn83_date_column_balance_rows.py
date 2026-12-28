"""mn83 (2026-12-28): a date or carry-forward column beside the balance word must not leave the prior block open over the current rows."""
from fin2.verification import machine_note as mn

_HEADER = ["일자", "내역", "주식수", "자본금"]


def _prior(rows):
    grid = [_HEADER] + rows
    return sorted(mn._prior_block_rows(grid))


def test_dated_prior_end_is_no_exact_marker_so_current_rows_stay():
    # 졸스 20140303000298 table 106
    rows = [["2012.04.01", "전기초", "23,496,363", "23,496,363"], ["2012.04.19", "신주인수권행사", "809,716", "809,716"],
            ["2013.03.31", "전기말", "25,500,777", "25,500,777"], ["2013.05.22", "유상증자", "1,300,000", "1,300,000"],
            ["2013.12.31", "분기말", "28,891,368", "28,891,368"]]
    assert _prior(rows) == [1, 2, 3]


def test_carry_word_beside_current_opening_closes_the_prior_block():
    # 에스바이오메딕스 20190814001560 table 64
    rows = [["전기초", "이월", "1,453,094", "726,547,000"], ["2018.06.29.", "수익증권 전환", "58,572", "29,286,000"],
            ["전반기말", "", "2,362,679", "1,181,339,500"], ["당기초", "이월", "2,382,679", "1,191,339,500"],
            ["2019.06.13.", "주식선택권의 행사", "3,000", "1,500,000"]]
    assert _prior(rows) == [1, 2, 3]


def test_date_beside_current_opening_closes_the_prior_block():
    # 온코크로스 20241107000217 table 28
    rows = [["전기초", "2023년 01월 01일", "8,801,334", "4,400,667,000"], ["전기말", "2023년 12월 31일", "10,392,247", "5,196,123,500"],
            ["당기초", "2024년 01월 01일", "10,392,247", "5,196,123,500"], ["", "2024년 08월 28일", "27,660,000", ""]]
    assert _prior(rows) == [1, 2]


def test_total_right_under_a_dated_prior_end_stays_prior():
    # JYP 20200330003245 table 135: the table is the prior period's, its '합계' line must stay reported
    rows = [["2018-01-01", "전기초", "31,834,080", "128"], ["2018-12-31", "전기말", "32,955,786", ""],
            ["합계", "", "365", "11,722,991,802"]]
    assert _prior(rows) == [1, 2, 3]
