"""R2-결측 (2026-12-06, 사용자 결정): a comma-broken amount cell is not read as a number.

Printed '581,40' must not become 58,140 (not in the source) — the cell stays None and the
printed text is kept by the caller in value_raw (R0-2). Well-formed amounts are unchanged.
"""
import pytest

from parser.common.amount_normalizer import parse_amount


@pytest.mark.parametrize("cell", ["581,40", "32,75", "185,76", "92,31386,801", "1,074,7100"])
def test_broken_comma_group_is_not_an_amount(cell):
    assert parse_amount(cell, 1000) is None


@pytest.mark.parametrize("cell,expected", [
    ("2,000", 2000),
    ("1,127,680", 1127680),
    ("(477,298)", -477298),
    ("1,106.52", 1107),       # decimal FX/price stays readable
    ("-466,274", -466274),
])
def test_well_formed_amounts_unchanged(cell, expected):
    assert parse_amount(cell, 1) == expected


def test_malformed_comma_cell_detector_for_row_keeping():
    from parser.common.amount_normalizer import is_malformed_comma_amount_cell as f
    assert f("32,75") and f("581,40") and f("92,31386,801") and f(" 1,2 ")
    assert not f("1,234") and not f("(1,234)") and not f("1,106.52") and not f("12") and not f("")
