"""mn88: a stray mark behind a number and a prior banner with a blank last cell no longer hide current-period cells."""
import pytest

from fin2.verification import machine_note as mn


@pytest.mark.parametrize("cell, want", [
    ("86727,", 86727),                              # 제일파마홀딩스 20151116000485
    ("(-)77,209,", -77209),                         # 파수AI 20160516002327
    ("327,747 .", 327747),                          # 화승엔터프라이즈 20210514000005
    ("(3,976,512)_", -3976512),                     # 엑시온그룹 20140530001346
    ("8,695,8\n08\n&cr;============", 8695808),     # 한섬 20171114001304
    ("3700원/주", 3700),                             # 티로보틱스 20210514001382
])
def test_stray_tail_is_read(cell, want, monkeypatch):
    assert mn._read_source_cell(cell) == want
    monkeypatch.setattr(mn, "_MN88_STRAY_TAIL", False)
    assert mn._read_source_cell(cell) != want


@pytest.mark.parametrize("raw, want", [("85,520,", 85520), ("(3,826,", -3826)])     # 한국알콜 20200515000136, 플랜티넷 20160330002242
def test_stored_print_reads_like_the_source_cell(raw, want):
    assert mn._read_db_raw(raw) == mn._read_source_cell(raw) == want


@pytest.mark.parametrize("cell", ["2018.12.31.", "2018.", "-,", "===", "주1,", "12.5%,"])
def test_non_amounts_stay_unread(cell):
    assert mn._read_source_cell(cell) is None


def _grid(last):
    return [["구분", "토지", "합계"],
            ["전기말", "전기말", last],
            ["취득금액", "1,392,208", "7,690,657"],
            ["당분기말", "당분기말", last],
            ["취득금액", "1,392,208", "8,937,678"]]


def test_prior_banner_with_blank_last_cell_is_no_header(monkeypatch):
    assert mn._prior_columns(_grid("")) == set()
    monkeypatch.setattr(mn, "_MN88_BANNER_WITH_BLANK_CELLS", False)
    assert mn._prior_columns(_grid("")) != set()


def test_prior_column_header_still_drops_its_column():
    grid = [["구분", "당기말", "전기말"], ["토지", "1,392,208", "7,690,657"]]
    assert mn._prior_columns(grid) == {2}
