"""mn114: a stored total in a row whose label is a sentence naming a price per share is no missing cell
(SK 20260318001157 consolidated table 1126)."""
from types import SimpleNamespace

from fin2.verification import machine_note as mn

_LABEL = ("주주간 약정-Resonac Holdings Corporation>종속기업인 SK에코플랜트㈜는 지분중 630,000주(15%)를 주당 5천원에 매도할 수 있는 "
          "권리를 보유하고 있습니다. 상기 약정에 따라 3,150백만원의 금융부채를 인식하고 있습니다.")


def _row(col_index, col_label, value_won, value_raw=None, label=_LABEL):
    return SimpleNamespace(basis="consolidated", table_seq=1, row_order=1, label_raw=label, col_index=col_index,
                           col_label=col_label, value_won=value_won, value_raw=value_raw, adecimal=-6)


def _cleared(row, src):
    plain = _row(0, "금융부채", 7_000_000_000, label="약정")        # a table without amounts is not listed
    table = mn.tables_from_rows([plain, row])[0]
    return mn._take_skipped(table.skipped, src, "주주간약정-ResonacHoldingsCorporation")


def test_stored_total_of_a_sentence_row_clears_the_missing_cell():
    assert _cleared(_row(8, "금융부채", 3_150_000_000), 3150)


def test_per_share_column_is_not_cleared():
    assert not _cleared(_row(7, "약정 금액, 주당금액", 5_000_000_000), 5000)


def test_small_value_is_not_cleared():
    assert not _cleared(_row(8, "금융부채", 5_000_000), 5)


def test_per_share_label_that_is_no_sentence_is_not_cleared():
    assert not _cleared(_row(8, "당기", 3_150_000_000, label="주당 배당금총액"), 3150)
