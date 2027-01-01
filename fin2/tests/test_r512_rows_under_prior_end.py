"""R512 - the rows below the prior end balance that repeat the rows below the current end balance are prior rows."""
from types import SimpleNamespace

from fin2.extract import note_scope as ns

# 상상인 20220816002380 separate table 32 (row 5 is a blank spacer row that the extractor marks as prior)
_LABELS = {0: "당기초장부가액", 1: "감가상각", 2: "당반기말장부가액", 3: "취득원가", 4: "감가상각누계액",
           6: "전기초장부가액", 7: "취득", 8: "감가상각", 9: "처분", 10: "전반기말장부가액", 11: "취득원가",
           12: "감가상각누계액"}
_MARKS = [("separate", 32, 0, ("current_open", True, False)), ("separate", 32, 2, ("current_end", True, False)),
          ("separate", 32, 5, 1), ("separate", 32, 6, ("prior_open", True, False)),
          ("separate", 32, 10, ("prior_end", True, False))]
_PRIOR_TO_END = [5, 6, 7, 8, 9, 10]


def _gone(labels, marks=_MARKS):
    lines = [SimpleNamespace(statement="note", basis="separate", table_seq=32, row_order=r, label_raw=l)
             for r, l in labels.items()]
    return sorted(k[2] for k in ns.prior_row_block_keys(lines, marks=marks))


def test_repeated_tail_rows_belong_to_the_prior_block():
    assert _gone(_LABELS) == _PRIOR_TO_END + [11, 12]


def test_a_row_the_current_block_does_not_print_keeps_the_tail():
    assert _gone({**_LABELS, 12: "당기손익으로 인식한 금액"}) == _PRIOR_TO_END


def test_no_rows_below_the_current_end_keeps_the_tail():
    labels = {r: l for r, l in _LABELS.items() if r not in (3, 4)}
    assert _gone(labels) == _PRIOR_TO_END


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R512_ROWS_UNDER_PRIOR_END", False)
    assert _gone(_LABELS) == _PRIOR_TO_END
