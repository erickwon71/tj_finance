"""R471-d - more spellings of a fiscal term in the row blocks of R471 (order 0034). One unread spelling left every older block of
the table stored as current."""
import pytest

from fin2.extract import note_scope as ns


@pytest.mark.parametrize("head, no", [
    ("제 42 기당분기", 42), ("제 47 기 기말", 47), ("제 15기 1분기(2014년)", 15), ("제14기(2017년12월31일)", 14),
    ("제15기('18.1.1~3.31)", 15), ("제 20기(K-IFRS)", 20), ("제 8(당) 기말", 8), ("제 44 (당) 1분기말", 44), ("제 44 당 1분기", 44),
    ("제 42 기(전전)기", 42), ("제48(당) 기(*)", 48), ("제24기 1Q", 24), ("제16기 1/4분기", 16), ("제22기(연간)", 22),
    ("제15기(2013년도)", 15), ("제25기\n(당반기말)", 25), ("제43기", 43), ("제44(분)기", 44),
])
def test_term_spellings(head, no):
    assert ns.bare_term_no(head) == no


@pytest.mark.parametrize("head", [
    "제13기 정기주주총회", "제3분기", "제1분기말", "제20기결산우선주배당금", "제23기배당", "제2공장", "제1회 전환사채", "당기", "", None,
    "제5기숙사신축공사(건축,토목,기계)", "제12기(주주총회)",
])
def test_other_labels_are_no_term(head):
    assert ns.bare_term_no(head) is None


def test_older_blocks_are_prior():
    seq = [(0, "제 15기 1분기(2014년)", "매출채권"), (4, "제 14기 (2013년)", "매출채권"), (8, "제 13기 (2012년)", "매출채권")]
    assert ns.term_block_marks(seq) == {0: 0, 4: 1, 8: 1}
    assert ns.term_block_marks([(0, "제 8(당) 기말", "외화금융자산"), (2, "제 7(전) 기말", "외화금융자산")]) == {0: 0, 2: 1}


def test_table_test_is_unchanged():
    up = [(0, "제13기(2012년)", "매출채권"), (4, "제14기(2013년)", "매출채권")]
    apart = [(0, "제15기(2014년)", "매출채권"), (4, "제14기(2013년)", "배당금")]
    assert ns.term_block_marks(up) == {} and ns.term_block_marks(apart) == {}


def test_misprinted_term_number_brings_no_block_back():
    # 20140529000267 consolidated table 67: '제 41기 당분기' / '제 39기' / '제 38기'. The plain reader left 제38기 out already.
    seq = [(0, "제 41기&cr;당분기", "매출채권"), (5, "제 39기", "매출채권"), (10, "제 38기", "매출채권")]
    assert ns.term_block_marks(seq) == {5: 0, 10: 1}


def test_switch_off(monkeypatch):
    monkeypatch.setattr(ns, "_R471D_TERM_SPELLINGS", False)
    assert ns.term_block_marks([(0, "제42기당분기", "매출채권"), (4, "제41기", "매출채권")]) == {}
    assert ns.bare_term_no("제43기") == 43
