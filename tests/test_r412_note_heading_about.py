"""R412 - '2. 연결재무제표 주석에 관한사항' opens the notes zone, so note-zone rules (R403-b/R408/R409) apply
(Shinhwa Pretec 20141201000058: note 33 '연결현금흐름표' fragment opened a 2nd consolidated CF).

Synthetic XML only (no DB, no raw_report).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

import fin2.extract.statement_titles as S  # noqa: E402
from fin2.extract.statement_titles import is_legacy_note_marker  # noqa: E402
from fin2.extract.text import _detect_legacy_body_statement_tables  # noqa: E402


def _table(label, amount):
    return (f"<TABLE><TR><TD><P>과 목</P></TD><TD><P>제 15 기</P></TD></TR>"
            f"<TR><TD><P>{label}</P></TD><TD><P>{amount}</P></TD></TR>"
            f"<TR><TD><P>합계</P></TD><TD><P>333,333,333</P></TD></TR></TABLE>")


DOC = f"""<DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P><SPAN>연 결 현 금 흐 름 표 제 15 기 2014. 01. 01 부터 2014. 09. 30 까지 (단위 : 원)</SPAN></P>
{_table("영업활동현금흐름", "1,111,111,111")}
<P><SPAN>2. 연결재무제표 주석에 관한사항</SPAN></P>
<P>33. 현금흐름표</P>
<P><SPAN>현금은 </SPAN><SPAN>연결재무상태표</SPAN><SPAN>와 </SPAN><SPAN>연결현금흐름표</SPAN><SPAN>상의 금액이 일치합니다.</SPAN></P>
{_table("퇴직급여", "535,852,805")}
</SECTION-1></BODY></DOCUMENT>"""


def _run():
    return _detect_legacy_body_statement_tables(etree.fromstring(DOC.encode()), "A", include_sce=True)


def test_about_heading_is_a_note_marker():
    assert is_legacy_note_marker("2. 연결재무제표 주석에 관한사항")
    assert is_legacy_note_marker("7.별도재무제표 주석에 관한사항&cr; <TABLE")
    assert not is_legacy_note_marker("주석에 관한사항은 다음과 같이 기재하였습니다. 참조하시기 바랍니다.")


def test_note_fragment_after_about_heading_does_not_open_a_statement():
    assert len(_run().get("CF_C", [])) == 1


def test_switch_off_restores_old_behaviour(monkeypatch):
    monkeypatch.setattr(S, "_R412_NOTE_HEADING_ABOUT", False)
    assert len(_run().get("CF_C", [])) == 2
