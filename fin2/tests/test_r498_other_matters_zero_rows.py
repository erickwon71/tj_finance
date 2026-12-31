"""R498: a zero-row note extraction replaces the loaded body rows when R491 alone emptied it, and only then."""
from types import SimpleNamespace

import pytest

import fin2.extract.layer3_corrections as l3
from fin2.extract import legacy_notes as ln
from fin2.extract.report_lines import store_note_lines
from fin2.tests.test_r435_attachment_note_storage import RCEPT, _q, _row, session  # noqa: F401
from fin2.tests.test_r489_reload_attachment_notes import STALE, filing  # noqa: F401
from fin2.verification import ops


@pytest.fixture
def block_filing(filing, monkeypatch):  # noqa: F811
    """A filing whose loaded body rows are the 'other matters' block: only a reading without R491 yields them."""
    store_note_lines(filing.session, RCEPT, [_row("separate", 0)])
    filing.session.commit()
    monkeypatch.setattr(l3, "extract_xml_with_corrections",
                        lambda *_a, **_k: ([] if ln._R491_OTHER_MATTERS_BLOCK else [_row("separate", 0)], []))
    return filing


def test_rows_removed_by_r491_are_dropped_and_the_attachment_stays(block_filing):
    assert ops._reload_note(RCEPT, "t") == ("done", None)
    assert _q(block_filing.session) == [STALE[0]]              # the attachment is re-read (R489), the body rows are gone
    assert ln._R491_OTHER_MATTERS_BLOCK is True


def test_switch_off_keeps_the_old_guard(block_filing, monkeypatch):
    monkeypatch.setattr(ops, "_R498_DROP_OTHER_MATTERS_ROWS", False)
    status, err = ops._reload_note(RCEPT, "t")
    assert status == "failed" and "0행" in err
    assert ("separate", 0, None) in _q(block_filing.session)


def test_zero_rows_for_another_reason_are_still_a_failure():
    assert ops._zero_rows_by_r491(lambda: []) is False
    assert ops._zero_rows_by_r491(lambda: [SimpleNamespace(statement="BS")]) is False


def test_the_switch_is_restored_when_the_second_reading_raises():
    def _boom():
        raise OSError("down")

    with pytest.raises(OSError):
        ops._zero_rows_by_r491(_boom)
    assert ln._R491_OTHER_MATTERS_BLOCK is True
