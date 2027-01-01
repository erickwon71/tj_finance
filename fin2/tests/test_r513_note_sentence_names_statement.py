"""R513 - in the notes a sentence that mentions a statement is the caption of the table below it, so an empty <P></P>
between the two does not hide its unit. A bare statement heading stays a boundary, and the body path is unchanged."""
from __future__ import annotations

import pytest
from lxml import etree

from fin2.extract import text as tx
from fin2.extract.report_lines import note_column_units

_DATA = ("<TABLE><TR><TD>구분</TD><TD>당분기</TD></TR><TR><TD>연결당기순이익</TD><TD>4,359,519</TD></TR>"
         "<TR><TD>비용의 가산</TD><TD>38,416,973</TD></TR></TABLE>")
_CASH_FLOW = ("36. 현금흐름표(1) 당분기와 전분기 중 영업으로부터 창출된 현금흐름의 내용은 다음과 같습니다(단 위:천원).")   # 20160215000454


def _root(inner: str):
    return etree.fromstring(f"<BODY>{inner}</BODY>")


def _unit(table):
    cu = note_column_units(table, {0: "당분기"})
    return cu.multiplier(0), cu.source(0)


@pytest.mark.parametrize("caption, mult", [
    (_CASH_FLOW, 1_000),
    ("리스와 관련해 연결재무상태표에 인식된 금액은 다음과 같습니다(단위: 백만원).", 1_000_000),
    ("당사는 수익과 관련하여 손익계산서에 다음 금액을 인식하였습니다(단위 : 천원).", 1_000),           # 20261215000282
])
def test_sentence_over_an_empty_paragraph_declares_the_unit(monkeypatch, caption, mult):
    root = _root(f"<P>{caption}</P><P></P>{_DATA}")
    assert _unit(root[-1]) == (mult, "declared")
    monkeypatch.setattr(tx, "_R513_NOTE_SENTENCE_NAMES_STATEMENT", False)
    assert _unit(root[-1]) == (None, "undeclared")


def test_second_table_under_the_sentence_inherits():
    root = _root(f"<P>{_CASH_FLOW}</P>{_DATA}<P></P>{_DATA}")
    assert _unit(root[-1]) == (1_000, "inherited")


@pytest.mark.parametrize("heading", ["연결현금흐름표 제33기 (단위:백만원)", "라. 현금흐름표 (단위 : 백만원)"])
def test_bare_statement_heading_is_still_a_boundary(heading):
    root = _root(f"<P>{heading}</P><P></P>{_DATA}")
    assert _unit(root[-1]) == (None, "undeclared")


def test_a_table_naming_a_statement_is_still_a_boundary():
    title = f"<TABLE><TR><TD>{_CASH_FLOW}</TD></TR></TABLE>"
    root = _root(f"{title}<P></P>{_DATA}")
    assert tx.declaration_text(root[-1], note=True) is None


def test_body_lookback_is_unchanged():
    root = _root(f"<P>{_CASH_FLOW}</P><P></P>{_DATA}")
    assert tx.declaration_text(root[-1]) is None
    assert tx.inherited_declaration_text(root[-1]) is None
    assert tx.declared_unit(root[-1]) is None
