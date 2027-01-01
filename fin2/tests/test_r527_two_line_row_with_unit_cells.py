"""R527 - a two-line row is split line by line (R304) also when some cells print their numbers with a unit word, % or a
footnote mark (S-Oil 20160330004075 consolidated note table 122: the row was read as table header and vanished)."""
import pytest

import fin2.extract.report_lines as rl
import parser.xml.dart_xml_parser as dxp
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>3. 재무제표 주석</TITLE>
<P>배당금 (단위: 백만원)</P>
<TABLE><TR><TD>구 분</TD><TD>발행주식수</TD><TD>발행자본금</TD><TD>배당율</TD><TD>현금배당액</TD></TR>
"""
TAIL = """<TR><TD>합 계</TD><TD>116,420,639주</TD><TD>291,052</TD><TD></TD><TD>128,063</TD></TR>
</TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>"""
ROW = ("<TR><TD>보통주&cr;우선주</TD><TD>112,582,792주&cr;  3,837,847주(*)</TD><TD>281,457&cr;9,595</TD>"
       "<TD>44%&cr;44%</TD><TD>123,841&cr;4,222</TD></TR>\n")


def _rows(tmp_path, row):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + row + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return {(l.label_raw.strip(), l.col_index): l for l in lines if l.statement == "note"}


def test_first_row_is_split_and_no_header(tmp_path, monkeypatch):
    got = _rows(tmp_path, ROW)
    assert got[("보통주", 1)].value_won == 281_457_000_000 and got[("우선주", 1)].value_won == 9_595_000_000
    assert got[("보통주", 3)].value_won == 123_841_000_000 and got[("우선주", 3)].value_won == 4_222_000_000
    assert got[("우선주", 0)].value_raw == "3,837,847주(*)"
    assert got[("합 계", 1)].col_label == "발행자본금" and got[("합 계", 1)].value_won == 291_052_000_000
    monkeypatch.setattr(dxp, "_R527_UNIT_LINES", False)
    monkeypatch.setattr(rl, "_R527B_STACKED_AMOUNTS_END_HEADER", False)
    old = _rows(tmp_path, ROW)
    assert ("보통주", 1) not in old and "281,457" in old[("합 계", 1)].col_label


def test_unsplit_row_of_stacked_amounts_is_no_header(tmp_path, monkeypatch):
    # R527-b: a text cell with another line count keeps the row unsplit; its amounts still are no column titles
    row = ROW.replace("44%&cr;44%", "비고").replace("112,582,792주&cr;  3,837,847주(*)", "기명식")
    got = _rows(tmp_path, row)
    assert got[("합 계", 1)].col_label == "발행자본금"
    kept = got[("보통주우선주", 1)]
    assert kept.value_won is None and kept.value_raw == "281,457\n9,595"      # which line is whose is not guessed
    monkeypatch.setattr(rl, "_R527B_STACKED_AMOUNTS_END_HEADER", False)
    assert "281,457" in _rows(tmp_path, row)[("합 계", 1)].col_label


@pytest.mark.parametrize("old,new", [
    ("44%&cr;44%", "1,234&cr;(44%)"),             # an amount and its rate: one value, not two rows
    ("44%&cr;44%", "유동성&cr;단기"),              # text
    ("44%&cr;44%", "44%"),                         # one line for the whole row
    ("보통주&cr;우선주", "발행주식&cr;(단위: 주)"),   # the second line only qualifies the first
])
def test_other_rows_are_left_alone(tmp_path, old, new):
    raw = (HEAD + ROW.replace(old, new) + TAIL).encode()
    assert dxp._R296_MARK not in dxp._mark_stacked_rows(raw)


def test_no_split_without_a_plain_amount_pair():
    row = "<TR><TD>국내&cr;해외</TD><TD>12%&cr;15%</TD><TD>100주&cr;200주</TD></TR>"
    assert dxp._R296_MARK not in dxp._mark_stacked_rows((HEAD + row + TAIL).encode())


@pytest.mark.parametrize("old,new", [
    ("<TD>123,841&cr;4,222</TD>", "<TD>\n<SPAN>123,841&cr;</SPAN>\n<SPAN>4,222</SPAN>\n</TD>"),   # 20151116001376 table 52
    ("<TD>44%&cr;44%</TD>", "<TD>\n<SPAN>24%&cr;24%</SPAN>\n</TD>"),                             # 20181114002598 table 54
])
def test_span_wrapped_cell(tmp_path, old, new):
    got = _rows(tmp_path, ROW.replace(old, new))
    assert got[("보통주", 3)].value_won == 123_841_000_000 and got[("우선주", 3)].value_won == 4_222_000_000


def test_side_by_side_amounts_are_no_header(tmp_path, monkeypatch):
    # 20250827000521 table 176: '토지 | 12,000,000  6,240,000  3,600,000'
    row = "<TR><TD>토지</TD><TD>기명식</TD><TD>12,000,000  6,240,000  3,600,000</TD><TD></TD><TD>비고</TD></TR>"
    got = _rows(tmp_path, row)
    assert got[("합 계", 1)].col_label == "발행자본금"
    assert got[("토지", 1)].value_won is None and "6,240,000" in got[("토지", 1)].value_raw
    monkeypatch.setattr(rl, "_R527B_STACKED_AMOUNTS_END_HEADER", False)
    assert ("토지", 1) not in _rows(tmp_path, row)


def test_euc_kr_source():
    assert dxp._R296_MARK in dxp._mark_stacked_rows((HEAD + ROW + TAIL).encode("cp949"))
