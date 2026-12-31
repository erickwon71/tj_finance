"""R507: an amount column printed by ROWSPAN continuation rows is not part of the note label region."""
from lxml import etree

from fin2.extract import report_lines as rl


def _table(rows: str):
    return etree.fromstring(f"<TABLE><TBODY>{rows}</TBODY></TABLE>")


def _tr(*cells) -> str:
    out = []
    for cell in cells:
        text, span = cell if isinstance(cell, tuple) else (cell, 1)
        attr = f' ROWSPAN="{span}"' if span > 1 else ""
        out.append(f"<TD{attr}>{text}</TD>")
    return f"<TR>{''.join(out)}</TR>"


HEADER = _tr("구분", "지급보증액", "내역", "여신약정금액")
GUARANTEE = _table(HEADER
                   + _tr(("기타특수관계자", 3), "$480,000", "Usance LC", "$400,000")
                   + _tr("1,200,000", "일반대출", "1,000,000")
                   + _tr("1,800,000", "전자어음 지급보증", "1,500,000"))


def test_continuation_amounts_keep_their_column(monkeypatch):
    assert rl._grid_header_split(GUARANTEE, note=True)[2] == 1
    monkeypatch.setattr(rl, "_R507_CONTINUATION_AMOUNT_COLUMN", False)
    assert rl._grid_header_split(GUARANTEE, note=True)[2] == 3


def test_rows_carry_the_rowspan_label():
    grid, n_header, offset, _ = rl._grid_header_split(GUARANTEE, note=True)
    rows = rl._grid_body_rows(GUARANTEE, grid, n_header, offset, blank_first_label_fallback=True)
    assert [r.account_name for r in rows[1:]] == ["기타특수관계자", "기타특수관계자"]
    assert [r.amounts[0] for r in rows[1:]] == [1_200_000, 1_800_000]


def test_column_with_a_text_label_stays_in_the_label_region():
    table = _table(HEADER
                   + _tr(("기타", 3), "단기", "Usance LC", "400,000")
                   + _tr("1,200,000", "일반대출", "1,000,000")
                   + _tr("장기", "일반대출", "1,500,000"))
    assert rl._grid_header_split(table, note=True)[2] == 3


def test_body_statement_path_is_unchanged():
    assert rl._grid_header_split(GUARANTEE)[2] == 3
