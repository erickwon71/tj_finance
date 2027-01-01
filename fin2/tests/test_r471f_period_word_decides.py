"""R471-f: when every fiscal-term row prints 당 or 전, the printed word decides and a misprinted term number does not matter."""
import pytest

from fin2.extract import note_scope as ns
from fin2.verification import machine_note as mn


def rows(*heads):
    return [(i, h, "") for i, h in enumerate(heads)]


def test_misprinted_numbers_follow_the_word():
    # TCC 20190329003396 consolidated table 3: the last two pairs print last year's numbers
    seq = rows("제 61(당) 기", "제 60(전) 기", "제 60(당) 기", "제 59(전) 기")
    assert ns.term_block_marks(seq) == {0: 0, 1: 1, 2: 0, 3: 1}


def test_same_number_on_both_terms():
    # 에스엠국일 20180515001763 separate table 66
    assert ns.term_block_marks(rows("제40(당)기1분기", "진영지업㈜", "제40(전)기")) == {0: 0, 2: 1}


def test_lost_bracket_current_row_closes_the_prior_block():
    # TCC 20160330002186 consolidated table 5
    seq = rows("제 58(당) 기", "제 57(전) 기", "제 58당) 기", "제 57(전) 기")
    assert ns.term_block_marks(seq) == {0: 0, 1: 1, 2: 0, 3: 1}


def test_word_in_its_own_bracket():
    # 20220318000015 separate table 8
    assert ns.term_block_marks(rows("제24기\n(당기말)", "미수금", "23기\n(전기말)", "22기(전전기말)")) == {0: 0, 2: 1, 3: 1}


@pytest.mark.parametrize("heads", [
    ("제14(전)기", "제15(당)기"),                         # ascending: an equity roll-forward keeps its opening row
    ("제 47(당) 기", "제 46기"),                          # a term row without a word
    ("제 47(당) 기", "제 46(전) 기", "제 47 당 회계기간"),      # a period word this reader cannot place
    ("제 47(당) 기", "합계"),                            # no prior row
    ("제 47(당) 기", "10(전환사채)"),                      # no term at all
])
def test_other_tables_are_left_alone(heads):
    assert ns._worded_term_marks(rows(*heads)) == {}


def test_switch_off_restores_the_number_test(monkeypatch):
    monkeypatch.setattr(ns, "_R471F_PERIOD_WORD_DECIDES", False)
    assert ns.term_block_marks(rows("제 61(당) 기", "제 60(전) 기", "제 60(당) 기", "제 59(전) 기")) == {}


def test_machine_drops_the_same_rows():
    grid = [["구분", "유동자산"], ["제 61(당) 기", "3,612,436"], ["제 60(전) 기", "3,597,372"],
            ["제 60(당) 기", "54,349"], ["제 59(전) 기", "176,093"]]
    assert mn._prior_block_rows(grid) == {2, 4}
