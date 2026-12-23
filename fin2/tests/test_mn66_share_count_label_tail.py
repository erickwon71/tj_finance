"""mn66 - a share-count row label ('...가중평균유통보통주식수') is compared on both sides whatever remark follows it or spaces it prints."""
import pytest
from fin2.verification import machine_note as mn


@pytest.mark.parametrize("label", [
    "기본주당이익산정을위한가중평균유통보통주식수(*1)",
    "희석주당이익산정을위한가중평균유통보통주식수(B)",
    "희석주당순이익산정을위한가중평균유통보통주식수[F=D+E]",
    "희석주당이익산정을위한주식수(주)",
    "희석주당이익 산정을 위한 가중평균 유통보통주식 수",
    "기본주당이익계산을위한가중평균유통보통주식수(주1)",
])
def test_share_count_label_is_not_skipped_as_per_share(label):
    assert mn._is_share_count_label(label)
    assert not mn._per_share_label_skipped(label)


@pytest.mark.parametrize("label", ["기본주당순이익", "주당보상원가", "기본주당손익(손실)", "1주당 전환가격(주1)"])
def test_per_share_amount_label_stays_skipped(label):
    assert not mn._is_share_count_label(label)
    assert mn._per_share_label_skipped(label)


def test_switch_off_keeps_old_reading(monkeypatch):
    monkeypatch.setattr(mn, "_MN66_SHARE_COUNT_ANY_TAIL", False)
    assert not mn._is_share_count_label("희석주당이익산정을위한주식수(주)")
    assert mn._is_share_count_label("가중평균유통보통주식수(주1)")
