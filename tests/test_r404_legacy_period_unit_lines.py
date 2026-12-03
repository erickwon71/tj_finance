"""R404 - period / unit lines printed between a statement title and its table do not age the heading.

Biosolution 20140814000256: '재 무 상 태 표' + three '제 N 기 ... 현재' lines + '(단위 : 원)' + table = 5 elements.
Synthetic XML only (no DB, no raw_report).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

import fin2.extract.text as T  # noqa: E402
from fin2.extract.text import _detect_legacy_body_statement_tables, _is_period_or_unit_line  # noqa: E402


def _table(label, amount):
    return f"<TABLE><TR><TD><P>과 목</P></TD><TD><P>제 15 기</P></TD></TR><TR><TD><P>{label}</P></TD><TD><P>{amount}</P></TD></TR><TR><TD><P>부채총계</P></TD><TD><P>333,333,333</P></TD></TR></TABLE>"


def _doc(n_period_lines):
    periods = "".join(f"<P>제 {15 - i} 기 201{4 - i}. 06. 30 현재</P>" for i in range(n_period_lines))
    return f"""<DOCUMENT><BODY><SECTION-1><TITLE>XI. 재무제표 등</TITLE>
<P><SPAN>1. 재무제표</SPAN></P>
<P><SPAN>재  무  상  태  표</SPAN></P>
{periods}<P>(단위 : 원)</P>
{_table("자산총계", "1,111,111,111")}
<P><SPAN>손 익 계 산 서</SPAN></P>{_table("매출액", "2,222,222,222")}
</SECTION-1></BODY></DOCUMENT>"""


def _run(xml):
    return _detect_legacy_body_statement_tables(etree.fromstring(xml.encode()), "A", include_sce=True)


def test_three_period_lines_and_unit_line_are_bridged():
    g = _run(_doc(3))
    assert len(g.get("BS_S", [])) == 1 and len(g.get("IS_S", [])) == 1


def test_switch_off_restores_old_behaviour(monkeypatch):
    monkeypatch.setattr(T, "_R404_PERIOD_UNIT_LINE_NO_AGE", False)
    assert "BS_S" not in _run(_doc(3))


def test_period_or_unit_line_shape():
    assert _is_period_or_unit_line("제 15 기 2014. 06. 30 현재")
    assert _is_period_or_unit_line("(단위 : 원)")
    assert _is_period_or_unit_line("제 15(당) 기 2014년 1월 1일부터 2014년 6월 30일까지")
    assert not _is_period_or_unit_line("당사는 연결재무제표를 작성할 의무가 없습니다.")
    assert not _is_period_or_unit_line("제 15 기 반기 매출액은 1,000 입니다")


def test_unbounded_free_lines_are_capped():
    # more than _R404_MAX_FREE_LINES printed period lines: the heading expires again
    assert "BS_S" not in _run(_doc(9))


# ---- R405 - accounting-standard tag after the statement name -------------------------------------------
from fin2.extract import statement_titles as S  # noqa: E402


def test_r405_standard_suffix_is_accepted():
    f = S.classify_legacy_statement_heading
    assert f("가. 연결재무상태표(K-IFRS)", True) == ("consolidated", "BS")
    assert f("나. 별도포괄손익계산서(K-IFRS)", True) == ("separate", "IS")
    assert f("라. 별도현금흐름표(한국채택국제회계기준)", True) == ("separate", "CF")


def test_r405_prose_after_the_tag_is_still_refused():
    f = S.classify_legacy_statement_heading
    assert f("연결재무상태표(K-IFRS)의 주석은 다음과 같습니다", True) is None
    assert f("연결재무상태표(주석참조)", True) is None


def test_r405_switch_off(monkeypatch):
    monkeypatch.setattr(S, "_R405_STANDARD_SUFFIX", False)
    assert S.classify_legacy_statement_heading("가. 연결재무상태표(K-IFRS)", True) is None


# ---- R410 - period line that closes a parenthesised date range ------------------------------------------
def test_r410_period_line_with_closing_paren():
    assert _is_period_or_unit_line("제 16기 (당) 반기 (2014년 01월 01일부터 2014년 06월 30일 까지)")
    assert _is_period_or_unit_line("제 15기 (2013년 01월 01일부터 2013년 12월 31일 까지)")
    assert not _is_period_or_unit_line("제 16기 (당) 반기 (2014년 매출은 증가했습니다)")
