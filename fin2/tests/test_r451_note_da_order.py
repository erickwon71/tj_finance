"""R451: note D&A reads the note rows in printed order, so the current-period note set wins over an appended prior-year set."""
from types import SimpleNamespace as NS

from fin2.layer3 import note_da


def _r(section, seq, col, v):
    return NS(section_path=section, table_seq=seq, row_order=1, col_index=0, col_label=col,
              label_raw="감가상각비와 기타상각비", value_won=v)


CUR, PRIOR = _r("45. 현금흐름표", 231, "당반기", 50689), _r("49. 현금흐름표", 615, "당기", 96221)


def test_query_is_ordered():
    assert "ORDER BY n.table_seq, n.row_order, n.col_index" in str(note_da._ROWS_SQL)


def test_first_printed_set_wins():
    assert sum(note_da._note_da_canonicals_from_rows([CUR, PRIOR], "H1").values()) == 50689
