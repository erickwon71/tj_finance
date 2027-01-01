"""R519: note D&A printed in won under a '(단위: 천원)' heading (fin2/layer3/combine.py::_note_da_in_won)."""
from fin2.layer3.combine import _note_da_in_won

CASTEC = {"note.depreciation": 6_612_914_373_000, "note.amortization": 551_515_003_000}   # 20141201000165 note 21
ASSETS = 203_371_398_812


class _Session:
    def __init__(self, proved):
        self.proved, self.calls = proved, 0

    def execute(self, *_a, **_k):
        self.calls += 1
        return self

    def scalar(self):
        return self.proved


def test_proved_unit_error_is_read_in_won():
    got = _note_da_in_won(_Session(True), "r", "consolidated", CASTEC, ASSETS)
    assert got == {"note.depreciation": 6_612_914_373, "note.amortization": 551_515_003}


def test_impossible_but_unproved_is_dropped():
    assert _note_da_in_won(_Session(False), "r", "consolidated", CASTEC, ASSETS) == {}


def test_large_but_possible_and_unproved_is_kept():
    note = {"note.depreciation": 30_000_000_000}
    assert _note_da_in_won(_Session(False), "r", "separate", note, ASSETS) == note


def test_ordinary_share_never_queries():
    s = _Session(True)
    note = {"note.depreciation": 6_612_914_000}
    assert _note_da_in_won(s, "r", "separate", note, ASSETS) == note
    assert s.calls == 0


def test_unknown_total_assets_changes_nothing():
    s = _Session(True)
    assert _note_da_in_won(s, "r", "separate", CASTEC, None) == CASTEC
    assert s.calls == 0
