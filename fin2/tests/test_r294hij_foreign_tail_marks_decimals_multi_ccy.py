"""R294-h/i/j - more foreign-currency tails after a first-line won amount (found in 389 held note missing_row issues
with '&cr;' cells, 2026-12-17). h: the currency mark printed as '?' or placed between code and amount ('(EUR?350,000천)');
i: zero / dash / decimal mark amounts ('(￥0) ($4,000,000.00)', '($-)', 'USD 0.00'); j: code + amount + scale word without
parentheses ('USD 1,430천 JPY 1,130백만') and a lone '/' separator. A bare number after the tail, Korean words and a
lone '?' stay refused (R6)."""
from __future__ import annotations

import pytest

from fin2.extract.report_lines import split_amount_with_tail as f


@pytest.mark.parametrize("text,first", [
    ("464,903 (EUR?350,000천)", "464,903"),
    ("417,412 (EUR€350,000천)", "417,412"),
    ("23,563 (?18,022)", "23,563"),
    ("1,601,043 (￥174,000,000) ($-)", "1,601,043"),
    ("4,420,000 (￥0) ($4,000,000.00)", "4,420,000"),
    ("20,238,090 USD 0.00", "20,238,090"),
    ("540,642,754\nUSD 1,430천\nJPY 1,130백만", "540,642,754"),
    ("1,080,000 USD 2,400,000 / USD 1,200,000", "1,080,000"),
    ("204,000 USD 4,423,811 JPY 41,347,150 ?18,022.32", "204,000"),
])
def test_new_tails_read_the_first_line(text, first):
    assert f(text) == first


@pytest.mark.parametrize("text", [
    "5,000 ?", "5,000 ?5", "5,000 / 14,040,000", "5,000 USD 12,000,000 2,000,000,000",
    "5,000 서울", "5,000 (USD 47,625 포함)", "5,000 (미주,USD 5,000,000)", "5,000 USD 1 2",
])
def test_unrelated_tails_stay_refused(text):
    assert f(text) is None
