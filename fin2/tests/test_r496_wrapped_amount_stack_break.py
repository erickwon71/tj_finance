"""R496 - R246 across a SPAN / P wrapper: two stacked amounts of one cell must not glue into one number."""
import parser.xml.dart_xml_parser as dxp


def _cell(body: str) -> str:
    return dxp.sanitize_dart_xml(f"<TABLE><TR><TD>{body}</TD></TR></TABLE>".encode("utf-8")).decode("utf-8")


def test_closing_tag_between_amount_and_break():
    out = _cell("<SPAN>13,151,450</SPAN>&cr;238,565,644&cr;230,000")
    assert "</SPAN>&#10;238,565,644&#10;230,000" in out


def test_opening_tag_after_break():
    out = _cell("13,151,450&cr;<SPAN>238,565,644</SPAN>")
    assert "13,151,450&#10;<SPAN>238,565,644" in out


def test_printed_line_break_adds_no_second_break():
    out = _cell("<SPAN>1,058,262</SPAN>&cr;\n23,400,000")
    assert "&#10;" not in out


def test_non_amount_next_token_keeps_r224_deletion():
    out = _cell("<SPAN>2,003</SPAN>&cr;3차")
    assert "</SPAN>3차" in out


def test_switch_off(monkeypatch):
    monkeypatch.setattr(dxp, "_R496_WRAPPED_AMOUNT_BREAK", False)
    assert "</SPAN>238,565,644" in _cell("<SPAN>13,151,450</SPAN>&cr;238,565,644")
