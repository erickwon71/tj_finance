"""R430 / mn54 - '전기 신규계상액' and '당분기 신규계상액' are period banner rows of a roll-forward table body, like
'전기 변동액' / '당분기 변동액' (R417): the prior block is not loaded (R411), the current block is."""
from __future__ import annotations

from fin2.extract import note_scope as ns
from fin2.extract import report_lines as rl
from fin2.extract.report_lines import extract_report_lines

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<DOCUMENT><BODY>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE>
<SECTION-2><TITLE>3. 연결재무제표 주석</TITLE>
"""
TAIL = "</SECTION-2></SECTION-1></BODY></DOCUMENT>"
BODY = ("<P>(2) 변동 내역</P><P>(단위: 원)</P><TABLE><TR><TD>구분</TD><TD>사용권자산</TD><TD>리스부채</TD></TR>"
        "<TR><TD>기초잔액</TD><TD>897,528,751</TD><TD>798,527,371</TD></TR>"
        "<TR><TD>전기 신규계상액</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>리스료 현재가치</TD><TD>160,374,594</TD><TD>160,374,594</TD></TR>"
        "<TR><TD>전기 변동액</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>상각액</TD><TD>(412,838,984)</TD><TD>-</TD></TR>"
        "<TR><TD>당분기 신규계상액</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>리스료 현재가치</TD><TD>58,122,686</TD><TD>58,122,686</TD></TR>"
        "<TR><TD>당분기 변동액</TD><TD></TD><TD></TD></TR>"
        "<TR><TD>상각액</TD><TD>(383,499,323)</TD><TD>-</TD></TR></TABLE>\n")


def _vals(tmp_path):
    p = tmp_path / "n.xml"
    p.write_text(HEAD + BODY + TAIL, encoding="utf-8")
    lines = extract_report_lines(p, rcept_no="29990101000006", corp_code="99000001",
                                 report_fiscal_year=2024, report_fiscal_period="Q3", include_notes=True)
    return {l.value_won for l in lines if l.statement == "note" and l.value_won is not None}


def test_new_accrual_rows_follow_their_period_banner(tmp_path):
    v = _vals(tmp_path)
    assert 160374594 not in v and -412838984 not in v          # prior block
    assert 58122686 in v and -383499323 in v                    # current block


def test_banner_ranks():
    assert ns.body_period_banner("전기 신규계상액", ()) == 1
    assert ns.body_period_banner("당분기 신규계상액", ()) == 0
    assert ns.body_period_banner("신규계상액", ()) is None


def test_machine_reads_the_banner_rows_as_blocks():
    from fin2.verification.machine_note import _prior_block_rows
    grid = [["구분", "A"], ["전기 신규계상액", ""], ["행", "1,000"], ["당분기 신규계상액", ""], ["행", "2,000"]]
    assert _prior_block_rows(grid) == {1, 2}


def test_mn55_bracketed_marker_rows():
    from fin2.verification.machine_note import _prior_block_rows
    grid = [["구분", "A"], ["<당반기말>", ""], ["자산", "1,000"], ["<전기말>", ""], ["자산", "2,000"]]
    assert _prior_block_rows(grid) == {3, 4}
    grid2 = [["구분", "A"], ["[전기말]", ""], ["자산", "1,000"]]
    assert _prior_block_rows(grid2) == {1, 2}


def test_mn56_share_count_label_is_not_per_share():
    import fin2.verification.machine_note as mn
    from types import SimpleNamespace
    row = lambda lab: SimpleNamespace(basis="consolidated", table_seq=1, row_order=0, label_raw=lab, col_index=0,
                                      col_label="당반기", value_won=None, adecimal=0, value_raw="12,206,670주")
    ok = mn.tables_from_rows([row("기본주당순이익을 계산하기 위한 보통주식수")])
    skipped = mn.tables_from_rows([row("기본주당순이익")])
    assert ok and ok[0].amounts[0][0] == 12206670
    assert not skipped
