"""R508 - a share-count row stays a count whatever footnote / formula / unit tail its label carries."""
import pytest

from fin2.extract import units as u


@pytest.mark.parametrize("label", [
    "유통보통주식수(단위:천주)(*2)",                    # HMM 20170331005062: 93,294 was stored as 93,294,000,000
    "가중평균유통보통주식수(단위:주)(*)", "우선주 가중평균유통보통주식수（단위：주）", "교환대상주식 (단위:주)(*1)",
    "보유주식수(단위:주,좌)", "가중평균유통보통주식수(주1)", "가중평균유통보통주식수(B)(*1)", "발행주식수(보통주)",
    "배당받을 주식 수", "행사가능주식수㈜", "가중평균유통보통주식수②", "가중평균유통보통주식수[F=D+E]",
    "발행한 주식의 수: 보통주", "유통주식수의 기초수량", "자기주식수량", "주당이익>가중평균유통보통주식수(희석)(주2)",
])
def test_tailed_share_counts(label):
    assert u.row_label_is_tailed_share_count(label, "당기")


@pytest.mark.parametrize("label", [
    "기초발행주식수(자본금)", "주식수/금액", "지분법주식수입배당금", "행사가격(단위:원/주)", "기말행사가능한 주식수의 가중평균행사가격",
    "주식발행초과금", "(주)신한은행", "자기주식(363천주)", "현대그린파워(주) 주식(1,777.7만주)", "주식수수료", "매출액(단위:천원)", "", None])
def test_other_rows_are_untouched(label):
    assert not u.row_label_is_tailed_share_count(label, "당기")


def test_amount_column_keeps_its_amount():
    label = "유통주식수의 기말수량"
    assert not u.row_label_is_tailed_share_count(label, "자본>주식발행초과금")
    assert not u.row_label_is_tailed_share_count(label, "자본금")
    assert u.row_label_is_tailed_share_count(label, "장부금액>공시금액>누적")
    assert u.row_label_is_tailed_share_count("주식수(단위:주)(*)", "금액")          # the row's own unit wins


def test_switch(monkeypatch):
    monkeypatch.setattr(u, "_R508_SHARE_COUNT_TAILS", False)
    assert not u.row_label_is_tailed_share_count("유통보통주식수(단위:천주)(*2)", "당기")
