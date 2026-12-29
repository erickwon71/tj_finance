"""R468: a zero-row note extraction may replace the body note rows only when the body sends all its notes to an attached
report and that report's note rows are loaded."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import collector.attached_report as att
import collector.db as cdb
from fin2.verification import ops


def _session(has_attachment_rows: bool):
    class _S:
        def execute(self, *_a, **_k):
            return SimpleNamespace(first=lambda: (1,) if has_attachment_rows else None)

    @contextmanager
    def _sess():
        yield _S()

    return _sess


def _ref(hint):
    return SimpleNamespace(basis_hint=hint)


@pytest.mark.parametrize("refs, rows, expected", [
    ([_ref(None)], True, True),
    ([_ref("consolidated"), _ref(None)], True, True),
    ([_ref("both")], True, True),                   # R487: both bases are sent to the attachments
    ([_ref("consolidated")], True, False),         # the body may hold its own separate notes
    ([], True, False),                              # no referral sentence: zero rows is a reading failure
    ([_ref(None)], False, False),                   # nothing loaded from the attachment yet
])
def test_body_notes_are_attached(monkeypatch, refs, rows, expected):
    monkeypatch.setattr(att, "body_attached_refs", lambda _p: refs)
    monkeypatch.setattr(cdb, "get_session", _session(rows))
    assert ops._body_notes_are_attached("20140814000756", "x.xml") is expected


def test_switch_off_keeps_the_old_guard(monkeypatch):
    monkeypatch.setattr(att, "body_attached_refs", lambda _p: [_ref(None)])
    monkeypatch.setattr(cdb, "get_session", _session(True))
    monkeypatch.setattr(ops, "_R468_DROP_BODY_NOTES_WHEN_ATTACHED", False)
    assert ops._body_notes_are_attached("20140814000756", "x.xml") is False
