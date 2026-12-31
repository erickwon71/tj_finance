"""R511: a total name centred by blank lines beside a per-currency total cell is one row, not three."""
import parser.xml.dart_xml_parser as dxp


def _doc(name: str, value: str, prior: str) -> bytes:
    return (
        '<DOCUMENT><SECTION-2><TITLE ATOC="Y">5. 재무제표 주석</TITLE><TABLE><TBODY>'
        f'<TR><TD COLSPAN="2">{name}</TD><TD>{value}</TD><TD>{prior}</TD></TR>'
        '</TBODY></TABLE></SECTION-2></DOCUMENT>'
    ).encode("utf-8")


FX = "3,600,000&cr;\n<SPAN>USD 36,960,232.00&cr;CNY 199,100,000.00</SPAN>\n"
FX_PRIOR = "4,752,000&cr;\n<SPAN>USD 29,600,232.00&cr;CNY 189,750,000.00</SPAN>\n"


def _marked(raw: bytes) -> bool:
    return dxp._R296_MARK in dxp._mark_stacked_rows(raw)


def test_centred_total_name_is_not_split():
    assert not _marked(_doc("&cr;합 계&cr;", FX, FX_PRIOR))


def test_switch_off_keeps_the_old_split(monkeypatch):
    monkeypatch.setattr(dxp, "_R511_CENTRED_NAME_CURRENCY_STACK", False)
    assert _marked(_doc("&cr;합 계&cr;", FX, FX_PRIOR))


def test_name_on_the_first_line_is_still_split():
    assert _marked(_doc("합 계&cr;&cr;", FX, FX_PRIOR))


def test_stack_of_won_amounts_is_still_split():
    assert _marked(_doc("&cr;합 계&cr;", "100,000&cr;200,000&cr;300,000", "-"))


def test_two_name_lines_are_still_split():
    assert _marked(_doc("&cr;원화&cr;외화", "1,000,000&cr;USD 1,000&cr;CNY 2,000", "-"))
