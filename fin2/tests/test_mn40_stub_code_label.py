"""mn40: a bare-digit code in the leading cell of a note row is the row label, not an amount (대창솔루션 20250321001102)."""
from fin2.verification import machine_note as mn


def test_stub_code_pattern():
    assert mn._STUB_CODE.match("24010700")
    assert not mn._STUB_CODE.match("24,010,700")      # a grouped amount stays an amount
    assert not mn._STUB_CODE.match("2024")            # a year / short number
    assert not mn._STUB_CODE.match("2024-01-24")


def test_switch_exists_and_tool_version():
    assert mn._MN40_STUB_CODE_LABEL is True
    assert mn.TOOL_VERSION == "mn40"
