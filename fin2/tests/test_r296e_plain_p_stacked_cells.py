"""R296-e - the R296-c stacked-cell split also applies when each cell is wrapped in one plain <P>."""
import parser.xml.dart_xml_parser as dxp

TITLE = "<SECTION-1><TITLE>3. 재무제표 주석</TITLE>".encode("utf-8")
MARK = dxp._R296_MARK


def _mark(*cells: str) -> bytes:
    row = "<TR>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>"
    return dxp._mark_stacked_rows(TITLE + row.encode("utf-8") + b"</SECTION-1>")


def test_plain_p_wrapped_name_and_value_cells_are_split():
    out = _mark("\n<P>파생상품부채</P>\n", "\n<P>1,906,170,000</P>\n",
                "\n<P>할인율&cr;변동성&cr;주가</P>\n", "\n<P>1.88%&cr;6.90%&cr;10,600</P>\n")
    assert out.count(MARK) == 4
    assert b"&cr;" not in out


def test_two_paragraphs_in_a_cell_stay_markup():
    out = _mark("<P>파생상품부채</P>", "<P>가</P><P>나</P>",
                "<P>할인율&cr;변동성&cr;주가</P>", "<P>1.88%&cr;6.90%&cr;10,600</P>")
    assert MARK not in out


def test_other_tags_inside_the_paragraph_stay_markup():
    out = _mark("<P>파생상품부채</P>", "<P><B>1</B></P>",
                "<P>할인율&cr;변동성&cr;주가</P>", "<P>1.88%&cr;6.90%&cr;10,600</P>")
    assert MARK not in out


def test_stacked_label_row_with_paragraphs_is_left_alone():
    # only the one-line-label path looks through <P>
    out = _mark("<P>가&cr;나&cr;다</P>", "<P>1,000&cr;2,000&cr;3,000</P>",
                "<P>4,000&cr;5,000&cr;6,000</P>")
    assert MARK not in out
