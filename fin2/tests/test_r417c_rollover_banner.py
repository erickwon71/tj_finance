"""R417-c: '전기말/당기초' banner is the current opening balance; '당기 변동액' / '전기 변동액' are period words;
a banner row swallowed by the header split is a body row (미스토홀딩스 20150331003731 table 31)."""
from pathlib import Path

import pytest

from fin2.extract import note_scope as ns
from parser.common import note_periods as np_


class _Cell:
    def __init__(self, text):
        self.text = text


def test_rollover_banner_is_current():
    assert ns.period_rank("전기말/당기초") == 0
    assert ns.body_period_banner("전기말/당기초", ["", ""]) == 0
    assert ns.period_rank("전기말/당기초>집기비품") == 0
    assert np_.period_rank_from_label("전기말/당기초>집기비품") == 0


def test_plain_prior_end_stays_prior():
    assert ns.period_rank("전기말") == 1
    assert np_.period_rank_from_label("전기말>건물") == 1
    assert ns.period_rank("전기말 잔액") == 1


def test_change_amount_banners_follow_their_period_word():
    assert ns.body_period_banner("당기 변동액", ["", ""]) == 0
    assert ns.body_period_banner("전기 변동액", ["", ""]) == 1
    # the word after 전기 still decides: these are not the prior period
    assert ns.period_rank("전기오류수정") is None
    assert ns.period_rank("전기요금") is None


def test_header_tail_banner_detection():
    assert ns.header_tail_is_period_banner([_Cell("전기초"), _Cell(""), _Cell("")])
    assert not ns.header_tail_is_period_banner([_Cell("구분"), _Cell("토지"), _Cell("건물")])
    assert not ns.header_tail_is_period_banner([_Cell("전기초"), _Cell("1,000"), _Cell("")])
    assert not ns.header_tail_is_period_banner([_Cell("합계"), _Cell(""), _Cell("")])
    # a current banner is not moved (its rows are current anyway)
    assert not ns.header_tail_is_period_banner([_Cell("당기말"), _Cell(""), _Cell("")])
    assert not ns.header_tail_is_period_banner([_Cell("전기말/당기초"), _Cell(""), _Cell("")])


# the corp folder name is stored NFD on disk: find it by the corp code instead of spelling the Korean name
_HITS = sorted(Path("/Users/taejin/Project/tj_finance/raw_report/KOSPI").glob("00195229_*/annual/2014/20150331003731.xml"))
_SRC = _HITS[0] if _HITS else Path("/nonexistent")


@pytest.mark.skipif(not _SRC.exists(), reason="raw_report not mounted")
def test_misto_table31_keeps_current_blocks_only():
    from fin2.extract.report_lines import extract_report_lines
    lines = extract_report_lines(_SRC, rcept_no="20150331003731", corp_code="00195229",
                                 report_fiscal_year=2014, report_fiscal_period="FY", include_notes=True)
    t = [l for l in lines if getattr(l, "statement", "") == "note" and l.table_seq == 31
         and l.basis == "consolidated" and l.col_index == 3]
    by_row = {l.row_order: l for l in t}
    # 전기말/당기초 block (the current opening balance) is loaded, with its printed amounts
    assert by_row[10].value_won == 53614696000
    assert by_row[14].label_raw == "취득 및 대체" and by_row[14].value_won == 5281417000
    # the prior blocks (전기초 / 전기 변동액) are not loaded
    assert not any(l.value_won == 54277807000 for l in t)
    assert not any(l.label_raw == "처분 및 폐기" and l.value_won == -1329899000 for l in t)
