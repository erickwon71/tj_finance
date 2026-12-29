"""mn95: a long sentence that quotes the notes ('재무제표에 대한 주석 11에서 ...') is no zone marker for the loader
(R416-c reads such a document through the implicit zones). The machine side keeps what that sentence opened and adds
the note tables in front of it."""
from fin2.verification import machine_note as mn


def _doc(body):
    return ('<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>'
            f"{body}</SECTION-1></BODY></DOCUMENT>")


def _table(amount):
    return f"<TABLE><TR><TD>보통예금</TD><TD>{amount}</TD></TR></TABLE>"


_STATEMENT = ("<TABLE><TR><TD>재무상태표 제 30 기 1분기말 2014.03.31 현재</TD></TR></TABLE>"
              "<TABLE><TR><TD>자산</TD><TD>9,999,999</TD></TR></TABLE>")
_SENTENCE = "<P>당사는 재무제표에 대한 주석 11에서 설명하는 바와 같이, 상기 차입금과 관련하여 담보를 제공하고 있습니다.</P>"
_EARLY = _table("5,000,000")
_LATE = _table("7,000,000")


def _amounts(tmp_path, body, switch=True):
    p = tmp_path / "doc.xml"
    p.write_text(_doc(body), encoding="utf-8")
    mn._MN95_SENTENCE_IS_NO_MARKER = switch
    try:
        tables, _ = mn.load_source_tables(str(p))
    finally:
        mn._MN95_SENTENCE_IS_NO_MARKER = True
    return [a[0] for t in tables for a in t.alt_amounts]


def test_tables_before_the_quoting_sentence_are_read(tmp_path):
    body = _STATEMENT + "<P>1. 일반사항</P>" + _EARLY + _SENTENCE + _LATE
    assert _amounts(tmp_path, body) == [5000000, 7000000]
    assert _amounts(tmp_path, body, switch=False) == [7000000]


def test_generic_heading_when_the_strict_openers_find_nothing(tmp_path):
    body = _STATEMENT + "<P>1. 현금및현금성자산</P>" + _EARLY + _SENTENCE + _LATE
    assert _amounts(tmp_path, body) == [5000000, 7000000]


def test_sentence_tables_stay_when_no_implicit_zone_opens(tmp_path):
    assert _amounts(tmp_path, _EARLY + _SENTENCE + _LATE) == [7000000]
