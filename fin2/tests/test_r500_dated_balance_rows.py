"""R500: '일자 | 구 분 | ...' roll-forward tables - the row label is the date alone, the balance word is the next cell."""
from types import SimpleNamespace

from fin2.extract import note_scope as ns


def test_dated_row_takes_the_balance_word_of_the_next_cell():
    assert ns.balance_mark("2025.01.01", ["전기초", "5,284,035"]) == (ns.PRIOR_OPEN, True, False)
    assert ns.balance_mark("2025.06.30", ["전반기말", "5,410,350", "-"]) == (ns.PRIOR_END, True, False)
    assert ns.balance_mark("2026.01.01", ["당기초", "21,767,715"]) == (ns.CURRENT_OPEN, True, False)


def test_no_balance_mark_for_movements_item_names_or_non_date_labels():
    assert ns.balance_mark("2025.03.06", ["주식매수선택권 행사", "69,616"]) is None
    assert ns.balance_mark("2025.01.01", ["전기초", "보통주", "100"]) is None      # an item name of its own
    assert ns.balance_mark("주식회사 가", ["전기초", "100"]) is None


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R500_DATE_LABEL_BALANCE", False)
    assert ns.balance_mark("2025.01.01", ["전기초", "5,284,035"]) is None


def test_prior_block_of_a_dated_table_is_left_out_and_the_current_block_kept():
    rows = [("2025.01.01", ["전기초", "10"]), ("2025.03.06", ["행사", "1"]), ("2025.06.30", ["전반기말", "11"]),
            ("2026.01.01", ["당기초", "20"]), ("2026.03.05", ["행사", "2"]), ("2026.06.30", ["당반기말", "22"])]
    lines = [SimpleNamespace(statement="note", basis="separate", table_seq=1, row_order=i, label_raw=label)
             for i, (label, _) in enumerate(rows)]
    marks = [("separate", 1, i, m) for i, (label, cells) in enumerate(rows)
             if (m := ns.balance_mark(label, cells)) is not None]
    assert ns.prior_row_block_keys(lines, marks) == {("separate", 1, i) for i in range(3)}
