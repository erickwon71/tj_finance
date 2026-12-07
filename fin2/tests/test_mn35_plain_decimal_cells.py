"""mn35 (2026-12-07, #259832 / #259841): a decimal cell without thousands grouping ('6928.76') is read as its
ROUND_HALF_UP integer on the alternative (copies) reading, like the loader stores it (mn17)."""
from fin2.verification import machine_note as mn


def test_plain_decimal_matches_the_decimal_cell_pattern():
    assert mn._DECIMAL_CELL.match("6928.76")
    assert mn._DECIMAL_CELL.match("6836.3")
    assert mn._DECIMAL_CELL.match("3,671.17원")          # grouped form keeps working
    assert not mn._DECIMAL_CELL.match("625")


def test_plain_decimal_cells_are_alternative_amounts_of_the_source_table(tmp_path):
    xml = ("<DOCUMENT><BODY><SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><SECTION-2><TITLE>5. 재무제표 주석</TITLE>"
           "<TABLE><THEAD><TR><TH>구분</TH><TH>a</TH><TH>b</TH></TR></THEAD><TBODY>"
           "<TR><TD>수량(톤)</TD><TD>625</TD><TD>2,375</TD></TR>"
           "<TR><TD>체결가</TD><TD>6928.76</TD><TD>6836.3</TD></TR>"
           "</TBODY></TABLE></SECTION-2></SECTION-1></BODY></DOCUMENT>")
    p = tmp_path / "d.xml"
    p.write_text(xml, encoding="utf-8")
    tables, _ = mn.load_source_tables(str(p))
    alt = set(tables[0].alt_values)
    assert {2375, 6929, 6836} <= alt          # 625 is below MIN_AMOUNT and not compared (mn2)
