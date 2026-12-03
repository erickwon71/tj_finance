"""R406: the bare SCE column name '기타자본' counts as an equity-changes column name."""
import fin2.extract.text as tx
from lxml import etree


def _tbl(*names):
    cells = "".join(f"<TD>{n}</TD>" for n in names)
    return etree.fromstring(f"<TABLE><TR>{cells}</TR></TABLE>")


def test_r406_bare_other_capital_makes_an_equity_changes_header():
    assert tx._looks_like_equity_changes_header(_tbl("구분", "자본금", "자본잉여금", "기타자본", "이익준비금", "자본합계"))


def test_r406_switch_off():
    tx._R406_BARE_OTHER_CAPITAL_COLUMN = False
    try:
        assert not tx._looks_like_equity_changes_header(_tbl("구분", "자본금", "자본잉여금", "기타자본", "이익준비금", "자본합계"))
    finally:
        tx._R406_BARE_OTHER_CAPITAL_COLUMN = True


def test_r406_two_names_still_not_enough():
    assert not tx._looks_like_equity_changes_header(_tbl("구분", "자본금", "기타자본", "총계"))
