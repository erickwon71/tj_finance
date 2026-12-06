"""R416 - note tables of an old-layout document (note zones printed as plain marker lines)."""
from lxml import etree

from fin2.extract.legacy_notes import legacy_note_tables_with_titles
from parser.xml.section_detector import SEC_CONSOL_NOTE, SEC_SEP_NOTE


def _tbl(text):
    return f"<TABLE><TR><TD>{text}</TD><TD>1,000</TD></TR></TABLE>"


def _root(body):
    return etree.fromstring(
        "<DOCUMENT><SECTION-1><TITLE>XI. 재무제표 등</TITLE>" + body + "</SECTION-1>"
        "<SECTION-1><TITLE>XII. 부속명세서</TITLE>" + _tbl("부속") + "</SECTION-1></DOCUMENT>")


def _kinds(res):
    return {k: [t for _, t in v] for k, v in res.items()}


def test_marker_paragraphs_open_consolidated_then_separate_zones():
    root = _root(
        _tbl("연결 재무상태표") +
        "<P>연결재무제표에 대한 주석</P><P>1. 회사의 개요</P>" + _tbl("개요표") +
        "<P>2. 현금</P>" + _tbl("현금표") +
        _tbl("별도 재무상태표") +
        "<P>별도재무제표에 대한 주석</P><P>1. 회사의 개요</P>" + _tbl("별도개요표"))
    keep = [t for t in root.iter("TABLE") if "재무상태표" in "".join(t.itertext())]   # keep proxies alive (id())
    res = legacy_note_tables_with_titles(root, {id(t) for t in keep})
    assert _kinds(res) == {
        SEC_CONSOL_NOTE: ["1. 회사의 개요", "2. 현금"],
        SEC_SEP_NOTE: ["1. 회사의 개요"],
    }


def test_statement_tables_before_any_marker_and_body_tables_are_not_notes():
    root = _root(_tbl("연결 재무상태표") + _tbl("연결 손익계산서"))
    assert legacy_note_tables_with_titles(root, set()) == {}


def test_plain_financial_statements_marker_is_the_separate_zone_and_brackets_are_ignored():
    root = _root("<P>2-2. [재무제표]에 대한 주석</P><P>1. 개요</P>" + _tbl("표"))
    assert list(legacy_note_tables_with_titles(root, set())) == [SEC_SEP_NOTE]


def test_about_marker_and_heading_table_marker():
    root = _root("<P>3. 재무제표에 관한 주석가. 연결재무제표에 관한 주석</P><P>1. 일반사항</P>" + _tbl("표1")
                 + "<TABLE><TR><TD>3 . 별도재무제표에 대한 주석</TD></TR></TABLE>" + _tbl("표2"))
    res = legacy_note_tables_with_titles(root, set())
    assert [k for k in res] == [SEC_CONSOL_NOTE, SEC_SEP_NOTE]


def test_bare_note_marker_opens_nothing_and_long_sentence_is_not_a_marker():
    root = _root("<P>* 주석</P>" + _tbl("표") +
                 "<P>재무제표에 관한 주석사항은 아래와 같습니다</P>" + _tbl("표2"))
    assert legacy_note_tables_with_titles(root, set()) == {}


def test_repeated_marker_line_keeps_the_note_numbering():
    root = _root("<P>연결재무제표에 대한 주석</P><P>1. 개요</P>" + _tbl("a")
                 + "<P>연결재무제표에 대한 주석 - 계속</P>" + _tbl("b"))
    res = legacy_note_tables_with_titles(root, set())
    assert [t for _, t in res[SEC_CONSOL_NOTE]] == ["1. 개요", "1. 개요"]
