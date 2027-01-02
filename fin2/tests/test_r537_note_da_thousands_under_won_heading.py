"""R537: note D&A printed in thousands under a '(단위: 원)' heading (fin2/layer3/combine.py::_note_da_in_thousands)."""
from fin2.layer3.combine import _NOTE_DA_OVERRIDE_COLS, _note_da_in_thousands
from fin2.layer3.unit_overrides import apply_unit_overrides

NOTE = {"note.depreciation": 1_104_991, "note.amortization": 29_881}   # 00925189 20200515000660 note 27
ASSETS = 150_000_000_000


class _Session:
    def __init__(self, proved):
        self.proved, self.calls = proved, 0

    def execute(self, *_a, **_k):
        self.calls += 1
        return self

    def scalar(self):
        return self.proved


def test_proved_unit_error_is_read_in_thousands():
    got = _note_da_in_thousands(_Session(True), "r", "separate", NOTE, ASSETS)
    assert got == {"note.depreciation": 1_104_991_000, "note.amortization": 29_881_000}


def test_small_but_unproved_is_kept():
    """A holding company really prints 3,255,900 won (00163114 2015 H1)."""
    note = {"note.depreciation": 3_255_900, "note.amortization": 726_484}
    assert _note_da_in_thousands(_Session(False), "r", "separate", note, 310_548_831_417) == note


def test_ordinary_share_never_queries():
    s = _Session(True)
    note = {"note.depreciation": 1_104_991_123}
    assert _note_da_in_thousands(s, "r", "separate", note, ASSETS) == note
    assert s.calls == 0


def test_amounts_read_in_thousands_never_query():
    s = _Session(True)
    note = {"note.depreciation": 433_000}
    assert _note_da_in_thousands(s, "r", "separate", note, ASSETS) == note
    assert s.calls == 0


def test_no_note_or_unknown_assets_changes_nothing():
    s = _Session(True)
    assert _note_da_in_thousands(s, "r", "separate", {}, ASSETS) == {}
    assert _note_da_in_thousands(s, "r", "separate", NOTE, None) == NOTE
    assert s.calls == 0


def test_manual_override_covers_the_checked_filings():
    col = {"depreciation": 3_391_686, "amortization": 1_312_747, "da_total": 4_704_433}   # 00149947 2020 Q1
    got = apply_unit_overrides("00149947", 2020, "Q1", "consolidated", _NOTE_DA_OVERRIDE_COLS, col)
    assert col == {"depreciation": 3_391_686_000, "amortization": 1_312_747_000, "da_total": 4_704_433_000}
    assert set(got) == set(col)
    col = {"da_total": 186_054}                                                           # 00120906 2016 Q1
    apply_unit_overrides("00120906", 2016, "Q1", "consolidated", _NOTE_DA_OVERRIDE_COLS, col)
    assert col == {"da_total": 186_054_000}


def test_manual_override_can_name_the_checked_amount():
    col = {"depreciation": 1_542_969, "amortization": 2_474_368, "da_total": 4_017_337}   # 00540447 2017 Q1
    got = apply_unit_overrides("00540447", 2017, "Q1", "consolidated", _NOTE_DA_OVERRIDE_COLS, col)
    assert col == {"depreciation": 414_631_000, "amortization": 525_328_000, "da_total": 939_959_000}
    assert got["da_total"]["declared_value"] == 4_017_337 and got["da_total"]["corrected_value"] == 939_959_000
