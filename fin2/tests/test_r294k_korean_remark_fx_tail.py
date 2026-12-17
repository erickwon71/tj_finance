"""R294-k (user decision A, 2026-12-17) - a parenthesised foreign amount with the printed remark words '포함',
'한도지급보증 포함' or the prefix '미주,' no longer blocks the won amount on the first line. Other Korean text is refused."""
from __future__ import annotations

import pytest

from fin2.extract.report_lines import split_amount_with_tail as f


@pytest.mark.parametrize("text,first", [
    ("63,920,099 &cr;(USD 47,500포함) ", "63,920,099"),
    ("70,180,010 (USD 50,500 포함)", "70,180,010"),
    ("2,874,476 (USD 2,394,000 한도지급보증 포함)", "2,874,476"),
    ("146,682,736 USD 2,000,000 (미주,USD 5,000,000)", "146,682,736"),
    ("35,248,889 (US D 29,389 포함)", "35,248,889"),
    ("11,700,993 (US$ 5,717,069 포함)", "11,700,993"),
    ("27,359,356 (USD 2,520천 포함)", "27,359,356"),
])
def test_remark_words_are_read(text, first):
    assert f(text) == first


@pytest.mark.parametrize("text", [
    "5,000 (USD 300,000 담보)", "5,000 (중소기업은행)USD 1,000,000 서울",
    "5,000 (기존: 2,500원)", "5,000 USD 1,000 포함",
])
def test_other_korean_text_stays_refused(text):
    assert f(text) is None
