"""R291-b: a two-line cell '(21,660)\\n91' is a pair amount - the row is kept with value_raw, value not read."""
import fin2.extract.report_lines as rl
from fin2.extract.report_lines import is_pair_amount_cell


def test_two_line_and_glued_pairs_are_pair_cells():
    for t in ("(21,660)\n91", "(1,163)\n1", "(4,264,792)\n(0)", "(21,660)91", "(61,689)11,010",
              "(4,264,792)(0)", "346,704\n(916)", "5,805,822 (6,364,923)"):
        assert is_pair_amount_cell(t), t


def test_cell_read_by_r427_keeps_its_value():
    assert not is_pair_amount_cell("(61,689)\n11,010") and not is_pair_amount_cell("(4,300,000)\n4,725,827")


def test_narrow_cases_stay_out():
    for t in ("1,234 5", "1,234 (주1)", "12\n(3)", "2016\n2015", "1,234", "(21,660)", "-\n-", "1,234\n(주1)", "34670491"):
        assert not is_pair_amount_cell(t), t


def test_switch_off_restores_old_behaviour(monkeypatch):
    monkeypatch.setattr(rl, "_R291B_TWO_LINE_PAIR", False)
    assert not is_pair_amount_cell("(21,660)\n91") and not is_pair_amount_cell("(21,660)91")
    assert is_pair_amount_cell("346,704\n(916)")
