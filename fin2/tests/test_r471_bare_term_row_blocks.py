"""R471: row blocks labelled with a bare fiscal term ('제14기 1분기>…' / '제13기>…') keep the newest term only."""
from types import SimpleNamespace

from fin2.extract import note_scope as ns
from fin2.verification import machine_note as mn


def _lines(labels):
    return [SimpleNamespace(statement="note", basis="separate", table_seq=1, row_order=i, label_raw=label, col_label="채권총액")
            for i, label in enumerate(labels)]


def _dropped(labels):
    return sorted(k[2] for k in ns.prior_row_block_keys(_lines(labels), marks=()))


def test_r471_older_terms_and_their_totals_are_prior():
    labels = ["제14기 1분기>매출채권", "제14기 1분기>미수금", "합계",
              "제13기>매출채권", "미수금", "합계", "제12기>매출채권", "합계"]
    assert _dropped(labels) == [3, 4, 5, 6, 7]


def test_r471b_newest_term_written_with_the_interim_word():
    for newest in ("제43기분기", "제43(1분)기", "제43(반)기말", "제43기 분기"):
        labels = [f"{newest}>매출채권", "합계", "제42기>매출채권", "합계", "제41기>매출채권"]
        assert _dropped(labels) == [2, 3, 4], newest


def test_r471_table_without_a_repeated_item_is_left():
    assert _dropped(["제14기>보증채무", "제13기>소송", "합계"]) == []


def test_r471_ascending_table_is_left():
    assert _dropped(["제12기>매출채권", "제13기>매출채권", "합계"]) == []


def test_r471_needs_the_term_right_below():
    assert _dropped(["제14기>매출채권", "제11기>매출채권"]) == []


def test_r471_words_after_the_term_are_no_period():
    assert _dropped(["제14기 정기주주총회>배당", "제13기 정기주주총회>배당"]) == []


def test_r471_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R471_BARE_TERM_ROW_BLOCKS", False)
    assert _dropped(["제14기>매출채권", "제13기>매출채권"]) == []


def test_r471_machine_opens_the_same_blocks():
    grid = [["구분", "계정과목", "채권총액"],
            ["제14기 1분기", "매출채권", "100"],
            ["합계", "합계", "100"],
            ["제13기", "매출채권", "90"],
            ["합계", "합계", "90"]]
    assert mn._prior_block_rows(grid) == {3, 4}
