"""R489: a reload re-reads the saved attachment notes too, and never wipes attachment rows it could not read again."""
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text

import collector.attached_report as att
import collector.db as cdb
import fin2.extract.layer3_corrections as l3
import fin2.extract.report_lines as rl
from fin2.extract.report_lines import ATT_TABLE_SEQ_BASE, store_note_lines
from fin2.tests.test_r435_attachment_note_storage import RCEPT, _q, _row, session  # noqa: F401
from fin2.verification import ops, source_files


@pytest.fixture
def filing(session, tmp_path, monkeypatch):  # noqa: F811
    """A filing with one saved consolidated attachment whose stored rows come from an older parser (tables 3 and 4)."""
    body = tmp_path / f"{RCEPT}.xml"
    body.write_text("<x/>")
    (tmp_path / f"{RCEPT}.att1.xml").write_text("<x/>")
    (tmp_path / f"{RCEPT}.att.json").write_text(json.dumps(
        {"attachments": [{"idx": 1, "basis": "consolidated", "status": "saved"}]}))
    session.execute(text("CREATE TABLE filings (rcept_no TEXT, corp_code TEXT, fiscal_year INTEGER, fiscal_period TEXT)"))
    session.execute(text("CREATE TABLE download_tasks (rcept_no TEXT, status TEXT, file_type TEXT, file_path TEXT, "
                         "viewer_xml_path TEXT)"))
    session.execute(text("INSERT INTO filings VALUES (:r, '00541437', 2014, 'FY')"), {"r": RCEPT})
    session.execute(text("INSERT INTO download_tasks VALUES (:r, 'completed', 'xml', :p, NULL)"), {"r": RCEPT, "p": str(body)})
    store_note_lines(session, RCEPT, [_row("consolidated", 3), _row("consolidated", 4)], source_doc=1)
    session.commit()

    class _S:                                        # SQLite has no set_config
        def __getattr__(self, name):
            return getattr(session, name)

        def execute(self, stmt, *a, **k):
            if "set_config" in str(stmt):
                return None
            return session.execute(stmt, *a, **k)

    @contextmanager
    def _sess():
        try:
            yield _S()
            session.commit()
        except Exception:
            session.rollback()
            raise

    env = SimpleNamespace(session=session, dir=tmp_path, body=[], attachment=[_row("consolidated", 3)])
    monkeypatch.setattr(cdb, "get_session", _sess)
    monkeypatch.setattr(l3, "extract_xml_with_corrections", lambda *_a, **_k: (env.body, []))
    monkeypatch.setattr(rl, "extract_report_lines", lambda *_a, **_k: env.attachment)
    monkeypatch.setattr(att, "body_attached_refs", lambda _p: [])
    return env


STALE = [("consolidated", ATT_TABLE_SEQ_BASE + 3, 1), ("consolidated", ATT_TABLE_SEQ_BASE + 4, 1)]


def test_reload_rereads_the_attachment(filing):
    filing.body = [_row("separate", 0)]
    assert ops._reload_note(RCEPT, "t") == ("done", None)
    assert _q(filing.session) == [("separate", 0, None), STALE[0]]


def test_zero_body_rows_do_not_fail_a_filing_with_attachment_notes_only(filing):
    assert ops._reload_note(RCEPT, "t") == ("done", None)
    assert _q(filing.session) == [STALE[0]]


def test_zero_body_rows_still_keep_the_loaded_body_rows(filing):
    store_note_lines(filing.session, RCEPT, [_row("separate", 0)])
    filing.session.commit()
    status, err = ops._reload_note(RCEPT, "t")
    assert status == "failed" and "0행" in err
    assert _q(filing.session) == [("separate", 0, None), *STALE]


@pytest.mark.parametrize("broken", ["zero_rows", "file_missing", "not_in_manifest"])
def test_unreadable_attachment_rolls_the_filing_back(filing, broken):
    filing.body = [_row("separate", 0)]
    if broken == "zero_rows":
        filing.attachment = []
    elif broken == "file_missing":
        (filing.dir / f"{RCEPT}.att1.xml").unlink()
    else:
        (filing.dir / f"{RCEPT}.att.json").unlink()
    status, err = ops._reload_note(RCEPT, "t")
    assert status == "failed" and broken in err
    assert _q(filing.session) == STALE


def test_missing_attachment_while_the_storage_is_down_is_deferred(filing, monkeypatch):
    filing.body = [_row("separate", 0)]
    (filing.dir / f"{RCEPT}.att.json").unlink()

    def _down(_p):
        raise source_files.SourceUnavailable("down")

    monkeypatch.setattr(source_files, "require_store", _down)
    with pytest.raises(OSError):                     # batch_reload turns an OSError into 'deferred'
        ops._reload_note(RCEPT, "t")
    assert _q(filing.session) == STALE


def test_body_that_suddenly_yields_the_attachment_basis_is_stopped(filing):
    filing.body = [_row("consolidated", 0)]
    status, err = ops._reload_note(RCEPT, "t")
    assert status == "failed" and "consolidated" in err
    assert _q(filing.session) == STALE


def test_filing_without_attachment_rows_does_not_look_for_a_manifest(filing, monkeypatch):
    filing.session.execute(text("DELETE FROM note_lines"))
    filing.body = [_row("separate", 0)]
    monkeypatch.setattr(att, "load_attachment_notes", lambda *_a: pytest.fail("must not be called"))
    assert ops._reload_note(RCEPT, "t") == ("done", None)


def test_switch_off_keeps_the_old_behaviour(filing, monkeypatch):
    monkeypatch.setattr(ops, "_R489_RELOAD_ATTACHMENT_NOTES", False)
    filing.body = [_row("separate", 0)]
    assert ops._reload_note(RCEPT, "t") == ("done", None)
    assert _q(filing.session) == [("separate", 0, None), *STALE]
