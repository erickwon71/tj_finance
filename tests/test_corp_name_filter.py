"""2026-12-26: the SPAC/REIT name filter must not drop ordinary companies whose name merely contains the letters."""
import pytest

from collector.corp_collector import _should_exclude


@pytest.mark.parametrize("name", ["메리츠금융지주", "블리츠웨이엔터테인먼트", "아인스팩씨엔에스", "메리츠증권", "삼성전자"])
def test_ordinary_company_is_kept(name):
    assert not _should_exclude(name)


@pytest.mark.parametrize("name", [
    "키움제10호스팩", "하나34호스팩", "메리츠제1호스팩", "신영스팩11호", "아이엠스팩1호", "디비금융스팩12호", "에스케이증권제14호기업인수목적",
    "롯데리츠", "SK리츠", "신한알파리츠", "이리츠코크렙부동산투자회사", "케이비제1호선박투자회사", "하나SPAC"])
def test_spac_reit_fund_is_dropped(name):
    assert _should_exclude(name)
