"""R413 — a cell printing the same small integer on two lines keeps its line break.

신원종합개발 20170515003358 (2017Q1 별도) table 149: the day count `90&cr;90` of a treasury-share row was
read as `9090` (R224 deleted the break). The printed text holds two numbers, so it must not become one.
"""


from parser.xml.dart_xml_parser import sanitize_dart_xml


def test_identical_pair_keeps_break():
    out = sanitize_dart_xml("<TD>90&cr;90</TD>".encode())
    assert out == b"<TD>90&#10;90</TD>"


def test_identical_pair_with_spaces_keeps_break():
    out = sanitize_dart_xml("<TD ALIGN=\"RIGHT\">  366&cr;366  </TD>".encode())
    assert b"&#10;" in out and b"&cr;" not in out


def test_differing_pair_is_still_joined():
    # `44&cr;6` may be one number split across lines (R202), so it stays joined as before.
    out = sanitize_dart_xml("<TD>44&cr;6</TD>".encode())
    assert b"&#10;" not in out and b"&cr;" not in out


def test_identical_pair_in_label_cell_untouched():
    # A label cell with a repeated number followed by more text is not a value cell.
    out = sanitize_dart_xml("<TD>2017&cr;2017년 1분기</TD>".encode())
    assert b"&#10;" not in out
