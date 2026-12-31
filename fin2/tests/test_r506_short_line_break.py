"""R506 - a short line before a comma-grouped amount keeps its line break."""
from parser.xml import dart_xml_parser as dxp


def _clean(xml: str) -> str:
    return dxp.sanitize_dart_xml(xml.encode("utf-8")).decode("utf-8")


def test_break_kept_when_gluing_gives_no_grouped_number():
    assert "<TD>1,296,817&#10;21&#10;25,231</TD>" in _clean("<TD>1,296,817&cr;21&cr;25,231</TD>")


def test_break_kept_after_a_grouped_line_even_if_glued_is_valid():
    assert "<TD>1,193,755&#10;21&#10;7,535</TD>" in _clean("<TD>1,193,755&cr;21&cr;7,535</TD>")


def test_break_kept_after_a_malformed_first_line():
    assert "<TD>1,3023&#10;17,960,000&#10;8,400</TD>" in _clean("<TD>1,3023&cr;17,960,000&cr;8,400</TD>")


def test_number_wrapped_inside_its_digits_stays_one_number():
    assert "<TD>25,231</TD>" in _clean("<TD>2&cr;5,231</TD>")


def test_whole_amount_line_is_left_to_the_other_rules():
    xml = "<TD>19,673,029 &cr;47,857,300 </TD>"
    assert "&#10;" not in _clean(xml)


def test_switch_off_restores_the_old_reading(monkeypatch):
    monkeypatch.setattr(dxp, "_R506_SHORT_LINE_BREAK", False)
    assert "<TD>1,296,817&#10;2125,231</TD>" in _clean("<TD>1,296,817&cr;21&cr;25,231</TD>")
