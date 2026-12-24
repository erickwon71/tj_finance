"""R444: a mixed cell (comma-grouped amount + other print) nobody reads is kept as value_raw only."""
import fin2.extract.report_lines as rl
from fin2.extract.report_lines import is_mixed_amount_cell


def test_mixed_cells_are_recognised():
    for t in ("28,100,000 4매", "3.85 6,332,840", "1,124회", "33,400 수준3", "4매3,300,000"):
        assert is_mixed_amount_cell(t), t


def test_other_cells_stay_out():
    for t in ("USD 49,900", "JPY 900,000,000", "52,765(USD50M)", "한국무역보험공사의 수입보험 인수 한도금액 1,455백만이 포함되어 있습니다", "56.12%", "수준3", "12,345", "이항옵션모형", "", "(21,660)91", "2,865\n-",
              "이 문장은 아주 길어서 값 칸이 아니라 문장이다 " * 4 + "1,234"):
        assert not is_mixed_amount_cell(t), t


def test_switch_off(monkeypatch):
    monkeypatch.setattr(rl, "_R444_MIXED_CELL", False)
    assert not is_mixed_amount_cell("28,100,000 4매")
