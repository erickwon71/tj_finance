"""mn61 - a block marker printed in round brackets ('(당기)', '(전기말)') opens / closes a block like the bare word."""
from fin2.verification import machine_note as mn

PAREN_GRID = [
    ["구분", "금액"],
    ["(당기)", ""],
    ["전기이월", "17,512,814"],
    ["(전기)", ""],
    ["전기이월", "17,512,814"],
    ["합 계", "6,392,177,110"],
]


def test_paren_marker_opens_prior_block():
    assert mn._prior_block_rows(PAREN_GRID) == {3, 4, 5}


def test_switch_off_keeps_old_reading(monkeypatch):
    monkeypatch.setattr(mn, "_MN61_PAREN_MARKER", False)
    monkeypatch.setattr(mn, "_MN112_PRIOR_SPAN_TO_TABLE_END", False)    # mn112 reads '(전기)' on its own
    assert mn._prior_block_rows(PAREN_GRID) == set()


def test_paren_prior_end_marker():
    grid = [["구분", "금액"], ["(전기말)", ""], ["부동산", "456,656"], ["(당기말)", ""], ["부동산", "497,727"]]
    assert mn._prior_block_rows(grid) == {1, 2}
