"""R435-b: attachments are written to the primary storage (NAS) and copied to the SD mirror."""
import json
from pathlib import Path

import pytest

import collector.storage_guard as sg
from collector import attached_report as ar
from scripts.qa import sync_attachments_to_primary as sync


@pytest.fixture
def roots(tmp_path, monkeypatch):
    nas, sd = tmp_path / "nas", tmp_path / "sd"
    for r in (nas, sd):
        (r / "KOSPI/1_A/2014").mkdir(parents=True)
    for mod in (sg, sync):
        monkeypatch.setattr(mod, "PRIMARY_ROOT", nas)
        monkeypatch.setattr(mod, "BACKUP_ROOT", sd)
    return nas / "KOSPI/1_A/2014", sd / "KOSPI/1_A/2014"


def _manifest(*idx):
    return json.dumps({"attachments": [{"idx": i, "dcm_no": str(i), "sha1": "x", "status": "saved"} for i in idx]})


def test_folder_is_on_the_primary_for_an_sd_source(roots):
    nas, sd = roots
    assert ar.attachment_folder(str(sd / "9.xml")) == nas
    assert ar.attachment_folder(str(nas / "9.xml")) == nas


def test_sync_uses_the_primary_folder():
    src = Path(ar.__file__).read_text(encoding="utf-8")
    body = src[src.index("def sync_attached_notes"):]
    assert "attachment_folder(src)" in body and "Path(src).parent" not in body
    assert body.index("fetch_attachment_notes(scraper") < body.index("mirror_attachments(folder, rcept)")


def test_mirror_copies_only_the_attachments(roots):
    nas, sd = roots
    for n in ("9.att1.xml", "9.att.json", "9.xml", "8.att1.xml"):
        (nas / n).write_text(n)
    assert ar.mirror_attachments(nas, "9") == 2
    assert sorted(p.name for p in sd.iterdir()) == ["9.att.json", "9.att1.xml"]


def test_backfill_fills_the_primary_and_keeps_the_old_manifest(roots, tmp_path):
    nas, sd = roots
    (sd / "9.att1.xml").write_text("new"); (sd / "9.att.json").write_text(_manifest(1, 2))
    (nas / "9.att.json").write_text(_manifest(2))
    files = list(sd.iterdir())
    sync.handle(files, False, None)
    assert not (nas / "9.att1.xml").exists()
    sync.handle(files, True, tmp_path / "bak")
    assert (nas / "9.att1.xml").read_text() == "new" and (nas / "9.att.json").read_text() == _manifest(1, 2)
    assert (tmp_path / "bak/9.att.json").read_text() == _manifest(2)


def test_backfill_never_overwrites_a_different_xml_or_a_richer_manifest(roots, tmp_path):
    nas, sd = roots
    (sd / "9.att1.xml").write_text("a"); (nas / "9.att1.xml").write_text("b")
    (sd / "9.att.json").write_text(_manifest(1)); (nas / "9.att.json").write_text(_manifest(1, 2))
    c = sync.handle(list(sd.iterdir()), True, tmp_path / "bak")
    assert c["xml", "CONFLICT"] == 1 and c["json", "CONFLICT"] == 1
    assert (nas / "9.att1.xml").read_text() == "b" and (nas / "9.att.json").read_text() == _manifest(1, 2)
