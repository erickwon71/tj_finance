"""mn41: a prior-period row marker in the THIRD cell (two rowspan-covered label cells before it) opens a prior block
(메드팩토 20250814000369: '관계기업' | 'Celloram,Inc.' | '당반기말' / '' | '' | '전 기 말')."""
from fin2.verification import machine_note as mn


def test_marker_in_third_cell_opens_prior_block():
    grid = [["구분", "", "", "자산", "부채"],
            ["관계기업", "Celloram,Inc.", "당반기말", "65,401,539", "48,454,677"],
            ["", "", "전 기 말", "944,695,500", "12,552,330"]]
    assert mn._prior_block_rows(grid) == {2}


def test_label_text_in_third_cell_is_no_marker():
    grid = [["a", "b", "당기말", "1,000"], ["", "", "전기말 잔액", "2,000"]]
    assert mn._prior_block_rows(grid) == set()
