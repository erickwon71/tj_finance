"""R509: a label cell and one amount cell stacked over the same 3+ lines are split even when the neighbour cells are not."""
from parser.xml import dart_xml_parser as dxp

MARK = b"&#57345;"
TITLE = "<SECTION-1><TITLE ATOC=\"Y\">3. 연결재무제표 주석</TITLE>".encode("utf-8")


def _row(*cells: str) -> bytes:
    return b"<TR>" + b"".join(b"<TD>" + c.encode("utf-8") + b"</TD>" for c in cells) + b"</TR>"


def _marked(*cells: str) -> bytes:
    return dxp._mark_stacked_rows(TITLE + _row(*cells) + b"</SECTION-1>")


LABEL = "토지&cr;건물&cr;기계장치"
AMOUNTS = "5,441,730 &cr;2,763,746 &cr;9,822,103"


def test_merged_value_and_wrapped_remark_neighbours():
    out = _marked(LABEL, AMOUNTS, "28,647,000", "장ㆍ단기차입금", "8,749,728", "대구,산업,&cr;국민")
    assert out.count(MARK) == 4                     # label and amount cell only
    assert "대구,산업,&cr;국민".encode("utf-8") in out


def test_neighbour_printed_with_paragraph_tags():
    out = _marked(LABEL, AMOUNTS, "<P>262,000,000</P>\n<P>JPY 450,000,000</P>")
    assert out.count(MARK) == 4


def test_second_amount_stack_is_left_alone():
    out = _marked(LABEL, AMOUNTS, "304,956,953 &cr;5,000,000", "은행")
    assert MARK not in out


def test_second_k_line_stack_with_digits_is_left_alone():
    out = _marked(LABEL, AMOUNTS, "3.1%&cr;3.2%&cr;3.3%", "은행&cr;은행")
    assert MARK not in out


def test_paragraph_stacked_amounts_in_neighbour_are_left_alone():
    out = _marked(LABEL, AMOUNTS, "<P>262,000,000</P><P>5,000,000</P>")
    assert MARK not in out


def test_amount_stack_with_a_dash_line_is_left_alone():
    assert MARK not in _marked(LABEL, "5,441,730&cr;-&cr;9,822,103", "28,647,000")


def test_one_wrapped_name_is_left_alone():
    name = "서울시 강동구 둔촌동&cr;517-3 토지, 건물&cr;(유형자산/투자부동산)"
    assert MARK not in _marked(name, AMOUNTS, "14,143,399")


def test_switch_off():
    dxp._R509_ONE_AMOUNT_COLUMN = False
    try:
        assert MARK not in _marked(LABEL, AMOUNTS, "28,647,000")
    finally:
        dxp._R509_ONE_AMOUNT_COLUMN = True
