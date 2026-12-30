"""mn108: a source table that another DB table holds value for value yields no missing cell from a second pairing
(서울반도체 20230515002933 consolidated table 33, 아이씨디 20240516002212 table 72)."""
from collections import Counter
from types import SimpleNamespace

from fin2.verification import machine_note as mn


def _src(amounts, idx=0, basis="consolidated"):
    s = mn.SrcTable(idx=idx, basis=basis)
    s.amounts = [(v, lab, 0, False) for v, lab in amounts]
    s.alt_amounts = list(s.amounts)
    s.values = tuple(v for v, _ in amounts)
    s.alt_values = s.values
    s.valueset = Counter(s.values)
    s.labels = frozenset(lab for _, lab in amounts)
    return s


def _rows(table_seq, items):
    return [SimpleNamespace(basis="consolidated", table_seq=table_seq, row_order=i, col_index=0, label_raw=lab,
                            col_label="", value_won=v, adecimal=0, value_raw=None)
            for i, (lab, v) in enumerate(items)]


_LOAN = [(12403895, "미지급배당금"), (5620, "임대보증금"), (12403895, "합계"), (5620, "합계")]
_FULL = _rows(30, [(lab, v) for v, lab in _LOAN])
_DIVIDEND = _rows(33, [("서울반도체", 12403895), ("합계", 12403895)])


def _missing(db_rows, src_tables):
    res = mn.compare(mn.tables_from_rows(db_rows), src_tables, True)
    return [(f["table_seq"], f["src"]) for f in res.findings if f["kind"] == "missing_cell"]


def test_no_missing_cell_from_a_source_table_stored_by_another_db_table():
    assert _missing(_FULL + _DIVIDEND, [_src(_LOAN)]) == []


def test_switch_off_reports_the_cells(monkeypatch):
    monkeypatch.setattr(mn, "_MN108_SOURCE_STORED_ELSEWHERE", False)
    # one 5,620 only: the '임대보증금' one is already cleared by mn31 (b) (same name and amount in table 30)
    assert _missing(_FULL + _DIVIDEND, [_src(_LOAN)]) == [(33, 5620)]


def test_partly_loaded_table_without_a_full_copy_is_still_reported():
    assert _missing(_DIVIDEND, [_src(_LOAN)]) == [(33, 5620), (33, 5620)]


def test_second_print_of_the_source_table_needs_its_own_full_copy():
    assert _missing(_FULL + _DIVIDEND, [_src(_LOAN, idx=0), _src(_LOAN, idx=1)]) == [(33, 5620)]


def test_short_source_table_is_left_alone():
    short = [(5000000, "매출채권"), (13200, "합계")]
    db = _rows(1, [(lab, v) for v, lab in short]) + _rows(2, [("매출채권", 5000000)])
    assert _missing(db, [_src(short)]) == [(2, 13200)]
