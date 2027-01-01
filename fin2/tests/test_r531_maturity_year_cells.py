"""R531 - a bare year printed in a maturity column ('만기 | 2014') is a date, not 2,014 thousand won."""
import pytest
from lxml import etree

import fin2.extract.report_lines as rl
import fin2.extract.units as u


@pytest.mark.parametrize("col", ["만기", "(단위: 천원)>만기", "만 기", "만기일", "만기(년)", "만기연도", "만료시기", "최장 만기일",
                                 "차입금, 만기", "만기(*1)", "당반기말>만기"])
def test_year_in_a_maturity_column(col):
    assert u.cell_is_maturity_year(col, "2014") is True
    assert u.cell_is_maturity_year(col, " 2029 ") is True


@pytest.mark.parametrize("col,raw", [
    ("만기", "2,014"),                  # a comma: an amount
    ("만기", "20,140"), ("만기", "1500"), ("만기", "2099"), ("만기", "20141231"), ("만기", ""), ("만기", None),
    ("만기보유금융자산", "2014"), ("만기 합계", "2014"), ("만기미도래채권", "2014"),
    ("만기>1년이내", "2014"),           # maturity analysis: the columns hold amounts
    ("당반기말", "2014"), (None, "2014"),
])
def test_other_cells_are_untouched(col, raw):
    assert u.cell_is_maturity_year(col, raw) is False


def _emit(monkeypatch):
    table = etree.fromstring(
        "<TABLE><TBODY>"
        "<TR><TD>차입처</TD><TD>만기</TD><TD>당반기말</TD></TR>"
        "<TR><TD>기업은행</TD><TD>2015</TD><TD>10,000,000</TD></TR>"
        "<TR><TD>산업은행</TD><TD>2014</TD><TD>550,800</TD></TR>"
        "</TBODY></TABLE>")
    decl = "(단위: 천원)"
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_CONSOL_NOTE: [(table, "16. 차입금")]})
    monkeypatch.setattr(rl, "note_column_units", lambda t, labels: u.ColumnUnits.from_declaration(decl, labels))
    monkeypatch.setattr(rl, "note_table_retained", lambda t: True)
    lines = []
    rl._emit_note_lines(table, emit=lines.append, corp_code="0", rcept_no="0", report_fiscal_year=2014, report_fiscal_period="H1")
    return {(l.label_raw, l.col_label.split(">")[-1]): (l.value_won, l.value_raw, l.unit_source) for l in lines}


def test_loader_keeps_the_year_as_print(monkeypatch):
    got = _emit(monkeypatch)
    assert got[("기업은행", "만기")] == (None, "2015", u.SRC_NON_MONEY)
    assert got[("산업은행", "당반기말")][0] == 550_800_000


def test_switch(monkeypatch):
    monkeypatch.setattr(u, "_R531_MATURITY_YEAR_CELLS", False)
    assert _emit(monkeypatch)[("기업은행", "만기")][0] == 2_015_000
