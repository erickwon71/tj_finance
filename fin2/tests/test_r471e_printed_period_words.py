"""R471-e: a '(당)' term row followed by '(전)' term rows opens prior blocks even when the blocks share no item label."""
import pytest

from fin2.extract import note_scope as ns


@pytest.fixture(autouse=True)
def _without_r471f(monkeypatch):
    """R471-f reads the same words before this test does (its own tests: test_r471f_period_word_decides.py)."""
    monkeypatch.setattr(ns, "_R471F_PERIOD_WORD_DECIDES", False)


# 에스엠국일 20240516000579 consolidated table 68: the balance date is part of the row label
DATED = [(0, "제47(당) 1분기", "관계기업>진영지업㈜>03월 31일"), (1, "제46(전) 기", "관계기업>진영지업㈜>12월 31일")]


def test_printed_words_mark_the_prior_row():
    assert ns.term_block_marks(DATED) == {0: 0, 1: 1}


def test_switch_off_keeps_the_old_reading(monkeypatch):
    monkeypatch.setattr(ns, "_R471E_PRINTED_PERIOD_WORDS", False)
    assert ns.term_block_marks(DATED) == {}


def test_older_terms_without_the_word_are_not_enough():
    assert ns.term_block_marks([(0, "제47(당) 기", "a"), (1, "제46기", "b")]) == {}


def test_first_term_without_the_current_word_is_not_enough():
    assert ns.term_block_marks([(0, "제47기", "a"), (1, "제46(전) 기", "b")]) == {}


def test_ascending_table_is_left_alone():
    assert ns.term_block_marks([(0, "제46(전) 기", "a"), (1, "제47(당) 기", "b")]) == {}


def test_unreadable_current_term_disqualifies_the_table():
    # TCC 20160330002186 separate table 5: '제 58당) 기' (lost bracket) below a '(전)' row is a current row
    seq = [(0, "제 58(당) 기", ""), (1, "제 57(전) 기", ""), (2, "제 58당) 기", ""), (3, "제 57(전) 기", "")]
    assert ns.term_block_marks(seq) == {}
