"""R407: header positions fold back to one per period when every data row spans the same COLSPAN pattern."""
from lxml import etree

from parser.xml import table_extractor as te


def _table(span_pattern, rows=4):
    def th(label, span):
        return f'<TH COLSPAN="{span}"><P>{label}</P></TH>'
    head = "<TH><P>구분</P></TH>" + "".join(th(f"{2012 + i}년", s) for i, s in enumerate(span_pattern))
    body = ""
    for r in range(rows):
        body += "<TR><TD>항목</TD>" + "".join(
            f'<TD COLSPAN="{s}">{(r + 1) * 100 + i}</TD>' for i, s in enumerate(span_pattern)) + "</TR>"
    return etree.fromstring(f"<TABLE><THEAD><TR>{head}</TR></THEAD><TBODY>{body}</TBODY></TABLE>")


def test_uniform_colspan_is_folded():
    t = _table((2, 2, 2))
    cols = te.parse_header_columns(t, allow_duplicate_subtype=True)
    assert len(cols) == 6
    folded = te.fold_spanned_header_columns(t, cols)
    assert [(c.position, c.period_key, c.period_rank) for c in folded] == [
        (0, "2012년", 2), (1, "2013년", 1), (2, "2014년", 0)]


def test_mixed_colspan_pattern_is_folded_per_group():
    t = _table((1, 3, 2))
    cols = te.parse_header_columns(t, allow_duplicate_subtype=True)
    folded = te.fold_spanned_header_columns(t, cols)
    assert [c.period_key for c in folded] == ["2012년", "2013년", "2014년"]


def test_no_span_unchanged():
    t = _table((1, 1, 1))
    cols = te.parse_header_columns(t, allow_duplicate_subtype=True)
    assert te.fold_spanned_header_columns(t, cols) is cols


def test_switch_off(monkeypatch):
    t = _table((2, 2, 2))
    cols = te.parse_header_columns(t, allow_duplicate_subtype=True)
    monkeypatch.setattr(te, "_R407_FOLD_SPANNED_HEADER", False)
    assert te.fold_spanned_header_columns(t, cols) is cols


def test_rows_with_different_patterns_unchanged():
    t = _table((2, 2, 2))
    tr = etree.fromstring("<TR><TD>x</TD><TD>1</TD><TD>2</TD><TD>3</TD></TR>")
    t.find("TBODY").append(tr)
    cols = te.parse_header_columns(t, allow_duplicate_subtype=True)
    assert te.fold_spanned_header_columns(t, cols) is cols
