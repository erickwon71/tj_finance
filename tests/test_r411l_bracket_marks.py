"""R411-l: bracketed prior-period row markers and the '전 기보증금액' column."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("label", ["< 전기 >", "<전분기>>매출액", "<전  기>>매출액", "(전기)", "[전기말]"])
def test_bracketed_prior_marker(label):
    assert ns.row_marker(label) == 1


def test_bracketed_current_marker_closes_the_block():
    assert ns.row_marker("<당분기>>매출액") == 0


@pytest.mark.parametrize("label", ["전기말(24.12)", "(전기오류수정)", "전기 이월분", "2018.12.31 (전기말)", "<전기요금>"])
def test_not_a_marker(label):
    assert ns.row_marker(label) is None


@pytest.mark.parametrize("label", ["전 기보증금액", "전기보증금액"])
def test_prior_guarantee_column(label):
    assert ns.is_prior_period_label(label)


@pytest.mark.parametrize("label", ["당 기>보증금액", "전기보증금", "(단위 : 백만원)>전기 이월분", "전기오류수정", "손상차손>전기이전", "전기공사수익"])
def test_other_columns_stay(label):
    assert not ns.is_prior_period_label(label)
