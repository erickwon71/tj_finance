"""R544: notes are read from the newest filing that holds note rows (an attachment-only amendment has none)."""
from types import SimpleNamespace

import pytest

from fin2.layer3 import combine


class _Session:
    def __init__(self, with_notes):
        self.with_notes, self.asked = set(with_notes), []

    def execute(self, _sql, params):
        self.asked.append(params["r"])
        return SimpleNamespace(fetchone=lambda: (1,) if params["r"] in self.with_notes else None)


@pytest.fixture
def chain(monkeypatch):
    filings = ["20240320001939", "20240320001504"]      # 이마트 2023 FY: [첨부정정] first, original second
    monkeypatch.setattr(combine, "_period_filings", lambda *a: filings)
    return filings


def test_attachment_amendment_without_notes_falls_back_to_the_original(chain):
    assert combine.select_note_rcept(_Session({chain[1]}), "00872984", 2023, "FY") == chain[1]


def test_canonical_with_notes_is_kept(chain):
    s = _Session(chain)
    assert combine.select_note_rcept(s, "00872984", 2023, "FY") == chain[0] and s.asked == [chain[0]]


def test_no_notes_anywhere_gives_the_canonical(chain):
    assert combine.select_note_rcept(_Session(()), "00872984", 2023, "FY") == chain[0]


def test_no_filing_and_switch_off(chain, monkeypatch):
    monkeypatch.setattr(combine, "_R544_NOTE_SOURCE_FILING", False)
    assert combine.select_note_rcept(_Session({chain[1]}), "00872984", 2023, "FY") == chain[0]
    monkeypatch.setattr(combine, "_period_filings", lambda *a: [])
    assert combine.select_note_rcept(_Session(()), "x", 2023, "FY") is None


def test_both_note_readers_use_it():
    src = open(combine.__file__, encoding="utf-8").read()
    assert src.count("= select_note_rcept(session, corp, fy, period)") == 2 and "= select_canonical_rcept(session" not in src
