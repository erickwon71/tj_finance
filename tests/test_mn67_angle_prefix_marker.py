"""mn67: '<전기말> <item>' opens a prior-period row block, like the loader (R411-l)."""
from fin2.verification import machine_note as mn


def test_angle_prefix_marker_opens_and_closes_the_block():
    grid = [["구분", "1년미만"], ["<당기말> 확정급여 지급액", "2,381,356"], ["<전기말> 확정급여 지급액", "1,459,977"]]
    assert mn._prior_block_rows(grid) == {2}
    grid = [["<전기말> 지급액", "1,459,977"], ["<당기말> 지급액", "2,381,356"]]
    assert mn._prior_block_rows(grid) == {0}


def test_other_angle_text_is_no_marker():
    assert mn._prior_block_rows([["<전기요금> 지급액", "1,459,977"], ["합계", "1,459,977"]]) == set()
