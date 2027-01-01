"""R532 - one printed amount split over two SPANs at a thousands comma is read as one amount, not as two lines."""
import xml.etree.ElementTree as ET

import parser.xml.dart_xml_parser as dxp
from parser.common.amount_normalizer import parse_amount


def _text(body: str, title: str = "3. 재무제표 주석") -> str:
    out = dxp.sanitize_dart_xml((f"<BODY><SECTION-2><TITLE>{title}</TITLE><TABLE><TR><TD>{body}</TD></TR></TABLE>"
                                 "</SECTION-2></BODY>").encode("utf-8"))
    return "".join(ET.fromstring(out).find(".//TD").itertext()).strip()


def test_split_before_the_comma_in_a_stacked_cell():
    # 동방아그로 20150817000446 separate table 51, row '합 계'
    assert _text("\n<SPAN>7,359</SPAN>\n<SPAN>,390</SPAN>\n<SPAN>&cr;171,494,200&cr;-</SPAN>\n").split() == ["7,359,390", "171,494,200", "-"]


def test_split_after_the_comma():
    assert _text("<SPAN>9,845,</SPAN>\n<SPAN>549</SPAN>\n<SPAN></SPAN>") == "9,845,549"


def test_number_split_twice():
    assert _text("<SPAN>1,</SPAN>\n<SPAN>234,</SPAN>\n<SPAN>567</SPAN>") == "1,234,567"


def test_leading_digit_split_off_as_well():
    # 20220317000960 separate table 6 '미지급금': joining only the comma split would leave '2 / 5,145' and lose the value
    assert _text("<SPAN>2</SPAN>\n<SPAN>5,</SPAN>\n<SPAN>145</SPAN>") == "25,145"


def test_only_one_piece_is_tagged():
    # 20241114000702 consolidated table 115 '합 계': read as 1,393
    assert _text("1,393\n<SPAN>,105,320</SPAN>USD \n<SPAN>4,062,284</SPAN>\n").split() == ["1,393,105,320USD", "4,062,284"]
    assert _text("(<SPAN>6,</SPAN>\n376)") == "(6,376)"


def test_untagged_line_break_is_left_alone():
    assert _text("7,359\n,390 <SPAN>A</SPAN>").split() == ["7,359", ",390", "A"]


def test_partly_joined_lone_number_is_left_to_the_reader():
    # 20140829001008 separate table 4 '단기투자자산' (20,000): empty SPANs cut the run, '2 / 0,000' would be read by nobody
    text = _text("<SPAN>2</SPAN>\n<SPAN></SPAN>\n<SPAN></SPAN>\n<SPAN>0,</SPAN>\n<SPAN>000</SPAN>")
    assert text.split() == ["2", "0,", "000"]
    assert parse_amount(text) == 20000


def test_split_without_a_comma_is_left_alone():
    assert _text("<SPAN>1</SPAN>\n<SPAN>73,918</SPAN>").split() == ["1", "73,918"]


def test_statements_are_not_touched():
    assert _text("<SPAN>7,359</SPAN>\n<SPAN>,390</SPAN>", title="2. 재무상태표").split() == ["7,359", ",390"]


def test_two_amounts_stay_apart():
    assert _text("<SPAN>7,359</SPAN>\n<SPAN>390</SPAN>").split() == ["7,359", "390"]
    assert _text("<SPAN>7,359</SPAN>\n<SPAN>1,390</SPAN>").split() == ["7,359", "1,390"]


def test_note_number_list_stays_apart():
    assert _text("<SPAN>4,</SPAN>\n<SPAN>12</SPAN>").split() == ["4,", "12"]
    assert _text("<SPAN>2013,</SPAN>\n<SPAN>2014</SPAN>").split() == ["2013,", "2014"]


def test_switch_off(monkeypatch):
    monkeypatch.setattr(dxp, "_R532_SPAN_SPLIT_AMOUNT", False)
    assert _text("<SPAN>7,359</SPAN>\n<SPAN>,390</SPAN>").split() == ["7,359", ",390"]
