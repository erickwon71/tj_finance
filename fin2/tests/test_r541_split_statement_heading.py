"""R541: a statement title split over SPANs, or glued to its section heading, keeps the consolidated basis."""
from lxml import etree

from fin2.extract.statement_titles import classify_legacy_statement_heading as classify
from fin2.extract.text import _detect_body_statement_tables

_ROWS = "".join(f"<TR><TD>{n}</TD><TD>{v}</TD></TR>" for n, v in (
    ("유동자산", "100,000"), ("자산총계", "300,000"), ("부채총계", "100,000"), ("자본총계", "200,000"),
    ("부채와자본총계", "300,000")))
_TABLE = f"<TABLE BORDER='1'><TBODY>{_ROWS}</TBODY></TABLE>"
_UNIT = "<TABLE BORDER='0'><TBODY><TR><TD>제 61(당) 1분기 2014년 06월 30일 현재</TD><TD>(단위 : 원)</TD></TR></TBODY></TABLE>"


def _codes(*titles):
    body = "".join(t + _UNIT + _TABLE for t in titles)
    root = etree.fromstring(
        f"<DOCUMENT><BODY><SECTION-1><TITLE ATOC='Y'>XI. 재무제표 등</TITLE>{body}</SECTION-1></BODY></DOCUMENT>")
    return {k: len(v) for k, v in _detect_body_statement_tables(root, "Z").items()}


def test_split_title_stays_consolidated():
    con = "<P><SPAN>가. 연 결</SPAN><SPAN> 재 무 상 태 표</SPAN></P>"
    sep = "<P><SPAN>가. 재 무 상 태 표</SPAN></P>"
    assert _codes(con, sep) == {"BS_C": 1, "BS_S": 1}


def test_title_glued_to_section_heading():
    assert classify("1. 연결재무제표 (1) 연결재무상태표", allow_numbered=True) == ("consolidated", "BS")
    assert classify("1. 연결재무제표 (1) 재무상태표", allow_numbered=True) == ("consolidated", "BS")
    assert classify("2. 재무제표 (1) 재무상태표", allow_numbered=True) == ("separate", "BS")


def test_separate_section_heading_closes_the_note_zone():
    got = _codes("<P>1. 연결재무제표 (1) 연결재무상태표</P>",
                 "<P>(5) 연결재무제표에 대한 주석</P><P>- 연결검토보고서를 참고하시기 바랍니다.</P><P>2. 재무제표</P><P>(1) 재무상태표</P>",
                 "<P>(2) 포괄손익계산서</P>", "<P>(4) 현금흐름표</P>")
    assert got == {"BS_C": 1, "BS_S": 1, "IS_S": 1, "CF_S": 1}
