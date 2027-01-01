"""R514 - in a '(단위 : USD, EUR, 천원)' commitment table the row's own currency code is the unit of its amount, not 천원."""
import pytest
from lxml import etree

import fin2.extract.report_lines as rl
import fin2.extract.units as u

DECL = "(단위 : USD, EUR, JPY, 천원)"


def _foreign(row, col="지급보증액", decl=DECL, others=()):
    cols = {0: col, **{i + 1: c for i, c in enumerate(others)}}
    return u.ColumnUnits.from_declaration(decl, cols).row_is_foreign_amount(row, 0)


@pytest.mark.parametrize("row,col,decl", [
    ("KEB하나은행>USD", "지급보증액", DECL),
    ("KEB하나은행>EUR", "당기말>한 도 금 액", DECL),
    ("USD", "금액(주1)", DECL),
    ("수입신용장>(USD)", "실행금액", "(원화단위: 천원, 외화단위: USD 등)"),
    ("운전자금대출>CNY", "약정한도", "(단위: 천RMB, 천원)"),
    ("외화대출>USD", "사용액", "(단위: 천달러, 천원)"),
])
def test_currency_row_is_foreign(row, col, decl):
    assert _foreign(row, col, decl) is True


@pytest.mark.parametrize("row,col,decl,others", [
    ("KEB하나은행", "지급보증액", DECL, ()),                       # no code: the won row of the same bank
    ("KEB하나은행>KRW", "지급보증액", DECL, ()),
    ("KEB하나은행>CNY", "지급보증액", DECL, ()),                   # the declaration does not name this currency
    ("USD", "지급보증액", "지급보증 내역 USD 340,000 (단위: 천원, EUR)", ()),     # named in the prose of the caption only
    ("원화환산액>USD", "지급보증액", DECL, ()),
    ("USD", "지급보증액", "(단위 : 천원)", ()),                    # won only
    ("USD", "금액", DECL, ("원화환산액",)),                        # the table has a separate won column
    ("USD", "금액", DECL, ("외화금액",)),                          # ... or a separate foreign column
    ("USD", "파생상품평가손익", DECL, ()),                         # these rows add up to the won total
    ("USD", "공정가치", DECL, ()),
    ("USD", "자산", DECL, ()),
    ("USD", "임차보증금", DECL, ()),
    ("USD", "당기말", DECL, ()),
])
def test_won_reading_is_kept(row, col, decl, others):
    assert _foreign(row, col, decl, others) is False


def test_switch(monkeypatch):
    monkeypatch.setattr(u, "_R514_CURRENCY_CODE_ROWS", False)
    assert _foreign("USD") is False


def test_fx_cell_of_a_currency_row():
    kw = dict(label="KEB하나은행>USD", col_label="지급보증액", declaration=DECL)
    assert rl.extract_fx_cell("24,634,980", **kw) == []
    (fx,) = rl.extract_fx_cell("24,634,980", row_is_foreign=True, **kw)
    assert (fx.currency, str(fx.amount_printed), fx.evidence, fx.declared_scale) == ("USD", "24634980", "row_code", 1)


def _emit(monkeypatch):
    table = etree.fromstring(
        "<TABLE><TBODY>"
        "<TR><TD>보증회사</TD><TD COLSPAN='2'>지급보증액</TD><TD>보증내역</TD></TR>"
        "<TR><TD ROWSPAN='3'>가나은행</TD><TD>USD</TD><TD>24,634,980</TD><TD ROWSPAN='3'>이행보증</TD></TR>"
        "<TR><TD>EUR</TD><TD>100,000</TD></TR>"
        "<TR><TD COLSPAN='2'>1,377,561</TD></TR>"
        "</TBODY></TABLE>")
    monkeypatch.setattr(rl, "assign_note_tables_with_titles", lambda root: {rl.SEC_CONSOL_NOTE: [(table, "31. 지급보증")]})
    monkeypatch.setattr(rl, "note_column_units",
                        lambda t, labels: u.ColumnUnits.from_declaration(DECL, labels))
    monkeypatch.setattr(rl, "note_table_retained", lambda t: True)
    lines, fx = [], []
    rl._emit_note_lines(table, emit=lines.append, emit_fx=fx.append, corp_code="0", rcept_no="0",
                        report_fiscal_year=2016, report_fiscal_period="Q1")
    return {l.label_raw.split(">")[-1]: l for l in lines}, fx


def test_loader_keeps_the_print_and_reads_the_won_row(monkeypatch):
    lines, fx = _emit(monkeypatch)
    usd = lines["USD"]
    assert (usd.value_won, usd.value_raw, usd.unit_source) == (None, "24,634,980", u.SRC_NON_MONEY)
    assert lines["가나은행"].value_won == 1_377_561_000
    assert [(f.fx.currency, str(f.fx.amount_printed)) for f in fx] == [("USD", "24634980"), ("EUR", "100000")]
