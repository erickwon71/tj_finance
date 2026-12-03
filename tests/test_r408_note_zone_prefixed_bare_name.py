"""R408 - inside the notes zone, a SPAN that is only '연결재무상태표' / '연결현금흐름표' is a sentence
fragment, not a statement title (Jindo 20141128001083 note 28 adjustment table read as a 2nd consolidated CF).

Synthetic XML only (no DB, no raw_report).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

import fin2.extract.text as T  # noqa: E402
from fin2.extract.text import _detect_legacy_body_statement_tables  # noqa: E402


def _table(label, amount):
    return (f"<TABLE><TR><TD><P>과 목</P></TD><TD><P>제 15 기</P></TD></TR>"
            f"<TR><TD><P>{label}</P></TD><TD><P>{amount}</P></TD></TR>"
            f"<TR><TD><P>합계</P></TD><TD><P>333,333,333</P></TD></TR></TABLE>")


DOC = f"""<DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P><SPAN>연 결 현 금 흐 름 표 제 15 기 2014. 01. 01 부터 2014. 09. 30 까지 (단위 : 원)</SPAN></P>
{_table("영업활동현금흐름", "1,111,111,111")}
<P><SPAN>분기재무제표에 대한 주석</SPAN></P>
<P>28. 현금흐름표</P>
<P><SPAN>현금은 </SPAN><SPAN>연결재무상태표</SPAN><SPAN>와 </SPAN><SPAN>연결현금흐름표</SPAN><SPAN>상의 금액이 일치합니다.</SPAN></P>
{_table("퇴직급여", "535,852,805")}
</SECTION-1></BODY></DOCUMENT>"""


def _run():
    return _detect_legacy_body_statement_tables(etree.fromstring(DOC.encode()), "A", include_sce=True)


def test_prefixed_bare_name_fragments_do_not_open_a_statement():
    g = _run()
    assert len(g.get("CF_C", [])) == 1


def test_switch_off_restores_old_behaviour(monkeypatch):
    monkeypatch.setattr(T, "_R403_BARE_STATEMENT_NAMES", frozenset(
        {"재무상태표", "대차대조표", "포괄손익계산서", "손익계산서", "현금흐름표", "자본변동표"}))
    assert len(_run().get("CF_C", [])) == 2


# ---- R409: parenthesised note number in front of a bare statement name -------------------------------
DOC409 = f"""<DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P><SPAN>현 금 흐 름 표 제 15 기 2014. 01. 01 부터 2014. 03. 31 까지 (단위 : 원)</SPAN></P>
{_table("영업활동현금흐름", "1,111,111,111")}
<P><SPAN>나. 재무제표에 대한 주석</SPAN></P>
<P><SPAN>(23) 현금흐름표</SPAN></P>
<P>(24) 공정가치</P>
{_table("현금및현금성자산", "535,852,805")}
</SECTION-1></BODY></DOCUMENT>"""


def _run409():
    return _detect_legacy_body_statement_tables(etree.fromstring(DOC409.encode()), "A", include_sce=True)


def test_numbered_bare_name_in_notes_is_not_a_title():
    assert len(_run409().get("CF_S", [])) == 1


def test_r409_switch_off_restores_old_behaviour(monkeypatch):
    monkeypatch.setattr(T, "_R409_NOTE_ZONE_NUMBERED_BARE_NAME", False)
    assert len(_run409().get("CF_S", [])) == 2
