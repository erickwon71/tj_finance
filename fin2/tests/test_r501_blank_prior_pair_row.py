"""R501 - the value-less prior row of a '당기말' / '전기말' pair under one name is no period banner."""
import re

import pytest

from fin2.extract import note_scope as ns
from fin2.extract.report_lines import extract_report_lines
from fin2.verification import machine_note as mn

# 에코프로 20170330001241 consolidated table 200: two entities are new this year, their '전기말' rows are blank
PAIRS = [
    ["에코프로", "당기말", "9,284,271", "5,611,637"],
    ["에코프로", "전기말", "22,385,387", "19,050,800"],
    ["에코프로비엠", "당기말", "25,329,709", "21,748,117"],
    ["에코프로비엠", "전기말", "", ""],
    ["에코프로이노베이션", "당기말", "1,288,299", "851,065"],
    ["에코프로이노베이션", "전기말", "", ""],
]


def test_blank_prior_rows_of_pairs():
    assert ns.blank_prior_pair_rows(PAIRS) == {3, 5}


def test_prior_row_printed_first():
    rows = [["A", "전기말", ""], ["A", "당기말", "1,000"], ["B", "당기말", "2,000"]]
    assert ns.blank_prior_pair_rows(rows) == {0}


def test_banner_under_a_rowspan_group_name_stays_a_banner():
    rows = [["차입금", "당기말", ""], ["차입금", "단기", "1,000"], ["차입금", "전기말", ""], ["차입금", "단기", "2,000"]]
    assert ns.blank_prior_pair_rows(rows) == set()


def test_a_column_whose_pairs_print_no_figure_is_not_read():
    rows = [["자산", "당기말", ""], ["자산", "전기말", ""], ["매출채권", "국내", "1,000"]]
    assert ns.blank_prior_pair_rows(rows) == set()


def test_unpaired_or_label_cell_banner_is_not_read():
    assert ns.blank_prior_pair_rows([["당기말", ""], ["A", "1,000"], ["전기말", ""], ["A", "2,000"]]) == set()
    assert ns.blank_prior_pair_rows([["A", "전기말", ""], ["B", "당기말", "1,000"]]) == set()


def _document(tmp_path, body_rows):
    """A filing with one note table. `body_rows` = the TR strings below the header."""
    head = "<TR><TD>부문</TD><TD>구분</TD><TD>합계</TD><TD>만기미도래</TD></TR>"
    path = tmp_path / "20170330001241.xml"
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?><DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>'
        "<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE><P>5. 매출채권</P><P>(단위: 천원)</P>"
        f"<TABLE><TBODY>{head}{''.join(body_rows)}</TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>",
        encoding="utf-8")
    return path


def _pair_rows():
    out = []
    for i, (name, word, *cells) in enumerate(PAIRS):
        name_cell = f'<TD ROWSPAN="2">{name}</TD>' if i % 2 == 0 else ""
        out.append(f"<TR>{name_cell}<TD>{word}</TD>" + "".join(f"<TD>{c}</TD>" for c in cells) + "</TR>")
    return out


def _stored(path):
    lines = extract_report_lines(str(path), rcept_no="20170330001241", corp_code="00000000", report_fiscal_year=2016,
                                 report_fiscal_period="FY", include_notes=True)
    prior = ns.prior_row_block_keys(lines)
    return [(l.label_raw, l.value_won) for l in lines if l.statement == "note" and not ns.note_line_excluded(l, lines)
            and (l.basis, l.table_seq, l.row_order) not in prior]


def test_the_entity_below_a_blank_prior_row_is_stored(tmp_path, monkeypatch):
    path = _document(tmp_path, _pair_rows())
    names = {re.split(">", label)[0] for label, _ in _stored(path)}
    assert names == {"에코프로", "에코프로비엠", "에코프로이노베이션"}
    assert len(_stored(path)) == 6                          # the prior figures stay out
    monkeypatch.setattr(ns, "_R501_BLANK_PRIOR_PAIR_ROW", False)
    assert "에코프로이노베이션" not in {re.split(">", label)[0] for label, _ in _stored(path)}


def test_the_machine_expects_the_same_rows(tmp_path, monkeypatch):
    path = _document(tmp_path, _pair_rows())
    amounts = [a[0] for t in mn.load_source_tables(str(path))[0] for a in t.amounts]
    assert amounts == [9284271, 5611637, 25329709, 21748117, 1288299, 851065]
    monkeypatch.setattr(ns, "_R501_BLANK_PRIOR_PAIR_ROW", False)
    assert 1288299 not in [a[0] for t in mn.load_source_tables(str(path))[0] for a in t.amounts]


@pytest.mark.parametrize("word", ["전기말", "전분기"])
def test_plain_banner_reading_is_unchanged(word):
    assert ns.body_period_banner(word, ["", ""]) == 1
