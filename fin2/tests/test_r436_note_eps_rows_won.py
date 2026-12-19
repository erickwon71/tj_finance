"""R436 (2026-12-19): an EPS row of a note table is read in won per share, not multiplied by the table unit.

HMM 20240320001402 tables 872/836 declare '(단위 : 백만원)' but print `기본주당손익 | 20,556`; the note loader
stored 20,556,000,000. Run: pytest fin2/tests/test_r436_note_eps_rows_won.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fin2.extract import units as u  # noqa: E402
from fin2.extract.report_lines import extract_report_lines  # noqa: E402


@pytest.mark.parametrize("label", [
    "기본주당손익", "희석주당손익", "기본주당이익", "희석주당순이익(손실)", "주당순이익(손실)", "주당이익",
    "기본 및 희석주당이익", "보통주 주당순이익", "연결기본주당순손실", "1. 기본주당이익(주1)",
    "연결포괄손익계산서>기본주당손익", "기본주당계속영업이익",
    # R436-b: label variants checked against the source (HMM-style 계속영업/중단영업, 우선주 rows, unit suffixes ...)
    "계속영업기본주당이익(손실)", "중단영업희석주당이익(손실)", "구형우선주기본주당순이익(손실)",
    "우선주 기본주당이익(단위:원/주)", "기본주당이익(손실) 합계", "1종 종류주식기본주당이익(손실)",
    "계속영업 보통주 기본주당이익(손실)(단위:원/주)", "기본주당이익(손실), 보통주 외의 참가적 지분상품",
    "7. 제1우선주주당손익", "주당이익(손실) (단위: 원) (주1)", "중단영업손익에 대한 주당이익(손실)",
    "계속영업과 중단영업주당이익", "보통주 소유주 귀속 주당순이익", "기본주당기순이익", "기본주당당분기순이익",
    "기본주당반기순손실", "기본주당이익(손실) :", "계속영업 \n기본보통주당\n이익", "기본주당손익(원)",
    "기본주당이익>계속영업 기본보통주당손익", "감독목적상 적립금 전입(환입) 후 주당조정이익",
])
def test_eps_labels(label):
    assert u.row_label_is_eps(label) is True


@pytest.mark.parametrize("label", [
    "지배기업주주당기순이익", "지배기업소유주지분 당기순이익", "주당 배당금", "행사가격", "주당 행사가격",
    "희석주당이익 산정을 위한 가중평균유통보통주식수", "기본주당이익 산정을 위한 당기순이익", "매출원가", "", None,
    # R436-b negatives: net incomes and share counts that merely contain 주당
    "2우선주당기순이익(*1)", "보통주당기순이익(손실)", "기본주당이익 계산에 사용된 순이익",
    "기본주당순이익 계산을 위한 가중평균보통주식수(자기주식 제외)", "주당 액면가액", "1주당 행사가격",
    "기본주당이익>지배기업의 소유주에게 귀속되는 당기순이익(손실)", "기본주당이익>우선주 배당금의 이익(손실) 조정",
])
def test_non_eps_labels(label):
    assert u.row_label_is_eps(label) is False


def test_switch_off(monkeypatch):
    monkeypatch.setattr(u, "_R436_NOTE_EPS_ROWS", False)
    assert u.row_label_is_eps("기본주당손익") is False


XML = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
<P>재작성 내역 (단위 : 백만원)</P>
<TABLE>
<TR><TD>구분</TD><TD>이전 보고금액</TD><TD>수정금액</TD><TD>재작성 금액</TD></TR>
<TR><TD>당기순이익</TD><TD>10,085,439</TD><TD>31,697</TD><TD>10,117,136</TD></TR>
<TR><TD>기본주당손익</TD><TD>20,556</TD><TD>65</TD><TD>20,621</TD></TR>
<TR><TD>희석주당손익</TD><TD>9,868</TD><TD>31</TD><TD>9,899</TD></TR>
</TABLE>
</SECTION-2></SECTION-1></BODY></DOCUMENT>"""


def _rows(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(XML, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000002", corp_code="99000002",
                                 report_fiscal_year=2024, report_fiscal_period="FY", include_notes=True)
    return [l for l in lines if l.statement == "note"]


def test_eps_rows_are_won_and_amounts_still_scaled(tmp_path):
    rows = _rows(tmp_path)
    eps = {(l.label_raw.strip(), l.col_index): l.value_won for l in rows if "주당" in l.label_raw}
    assert eps[("기본주당손익", 0)] == 20556 and eps[("기본주당손익", 2)] == 20621
    assert eps[("희석주당손익", 0)] == 9868
    assert all(l.adecimal == 0 for l in rows if "주당" in l.label_raw and l.value_won is not None)
    ni = {l.col_index: l.value_won for l in rows if l.label_raw.strip() == "당기순이익"}
    assert ni[0] == 10_085_439 * 1_000_000 and ni[2] == 10_117_136 * 1_000_000


def test_switch_off_restores_old_scaling(tmp_path, monkeypatch):
    monkeypatch.setattr(u, "_R436_NOTE_EPS_ROWS", False)
    eps = [l.value_won for l in _rows(tmp_path) if l.label_raw.strip() == "기본주당손익" and l.col_index == 0]
    assert eps == [20556 * 1_000_000]


def test_mn58_note_reference_cell_is_not_the_row_label(tmp_path):
    """mn58: `기본주당손익 | 39번 | 20,556` - the note-reference cell must not hide the 주당 label from the source-side skip."""
    import fin2.verification.machine_note as mn
    body = ("<TR><TD>당기순이익</TD><TD>31번,39번</TD><TD>10,085,439</TD><TD>31,697</TD></TR>"
            "<TR><TD>기본주당손익</TD><TD>39번</TD><TD>20,556</TD><TD>65,000</TD></TR>")
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           "<P>(단위 : 백만원)</P>"
           f"<TABLE><THEAD><TR><TH>구분</TH><TH>관련주석</TH><TH>이전</TH><TH>수정</TH></TR></THEAD><TBODY>{body}</TBODY></TABLE>"
           "</SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "p.xml"
    p.write_text(xml, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(p))
    amounts = {a[0] for t in tables for a in t.amounts}
    assert 10085439 in amounts and 65000 not in amounts
    assert mn._NOTE_REF_CELL.fullmatch("39번") and mn._NOTE_REF_CELL.fullmatch("19번,34번") and not mn._NOTE_REF_CELL.fullmatch("주1")
    assert mn._NOTE_REF_CELL.fullmatch("주석28") and mn._NOTE_REF_CELL.fullmatch("주석 7, 8, 25") and not mn._NOTE_REF_CELL.fullmatch("주석")
