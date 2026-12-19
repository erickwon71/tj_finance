"""R435 step 5: the daily driver's pure parts (state file rule, body trigger reading) and the collect_new wiring."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector import attached_report as ar                                   # noqa: E402

TODAY = date(2026, 12, 19)


def _mf(tmp_path, statuses):
    p = tmp_path / "x.att.json"
    p.write_text(json.dumps({"attachments": [{"status": s} for s in statuses]}), encoding="utf-8")
    return p


def test_no_manifest_means_fetch(tmp_path):
    assert ar._needs_fetch(tmp_path / "none.att.json", "20261210000001", TODAY)


def test_manifest_with_saved_attachment_is_final(tmp_path):
    assert not ar._needs_fetch(_mf(tmp_path, ["saved", "not_wanted"]), "20261210000001", TODAY)


def test_empty_manifest_is_retried_only_while_young(tmp_path):
    p = _mf(tmp_path, [])
    assert ar._needs_fetch(p, "20261210000001", TODAY)          # 9 days
    assert not ar._needs_fetch(p, "20261101000001", TODAY)      # 48 days
    assert not ar._needs_fetch(_mf(tmp_path, ["no_note_node"]), "20261101000001", TODAY)


def test_corrupt_manifest_is_fetched_again(tmp_path):
    p = tmp_path / "x.att.json"
    p.write_text("{not json", encoding="utf-8")
    assert ar._needs_fetch(p, "20261101000001", TODAY)


def test_body_attached_refs_reads_trigger_sentences(tmp_path):
    f = tmp_path / "b.xml"
    f.write_text("<DOCUMENT><P>상기 재무제표에 대한 주석은 첨부된 외부감사인의 검토보고서를 참조하시기 바랍니다.</P>"
                 "<P>* 중요한 소송사건은 첨부된 검토보고서의 주석을 참조하시기 바랍니다.</P></DOCUMENT>", encoding="utf-8")
    refs = ar.body_attached_refs(str(f))
    assert len(refs) == 1 and refs[0].basis_hint is None
    g = tmp_path / "c.xml"
    g.write_text("<DOCUMENT><P>주석은 본문에 있습니다.</P></DOCUMENT>", encoding="utf-8")
    assert ar.body_attached_refs(str(g)) == []


def test_sync_is_off_when_switch_off():
    ar._R435_ATTACHMENT_FETCH = False
    try:
        assert ar.sync_attached_notes(["00000001"], since="20260101")["candidates"] == 0
    finally:
        ar._R435_ATTACHMENT_FETCH = True


def test_collect_new_runs_the_step_inside_the_shared_batch_function():
    src = (Path(__file__).resolve().parents[2] / "scripts" / "collect_new.py").read_text(encoding="utf-8")
    body = src[src.index("def _run_standardize_batches"):src.index("def _gateb_stale_face_sql") if "def _gateb_stale_face_sql" in src else None]
    assert body.index("_sync_layer2_lines(ok)") < body.index("_sync_attached_notes(ok)") < body.index("_sync_shares_transcribe(ok)")
    # both call sites (main and --standardize-only) go through that function
    assert src.count("_run_standardize_batches(affected, args.timeout)") == 2
