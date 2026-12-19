"""R435 step 3: the attachment collector (no network: a fake scraper)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector import attached_report as ar                                   # noqa: E402

_PAGE = """<select id="att" onchange="changeAtt(this.value)"><option value="null">+첨부선택+</option>
<option value="rcpNo=20140829000403&amp;dcmNo=4316034" >2014.08.29&nbsp;
   반기연결검토보고서
</option>
<option value="rcpNo=20140829000403&amp;dcmNo=4316033" >2014.08.29&nbsp;
   반기검토보고서
</option>
<option value="rcpNo=20140829000403&amp;dcmNo=4316040" >2014.08.29&nbsp;정관</option>
<option value="rcpNo=20140829000403&amp;dcmNo=4316041" >2014.08.29&nbsp;감사의감사보고서</option>
<option value="rcpNo=20140829000403&amp;dcmNo=4316042" >2014.08.29&nbsp;내부회계관리제도운영보고서</option>
</select><select id="x"><option value="rcpNo=1&amp;dcmNo=999">다른 목록 감사보고서</option></select>"""


def _toc(dcm, title="반기재무제표에 대한 주석", length=300000):
    return (f"var node1 = {{}};\nnode1['text'] = \"검 토 보 고 서\";\nnode1['id'] = \"1\";\nnode1['rcpNo'] = \"20140829000403\";\n"
            f"node1['dcmNo'] = \"{dcm}\";\nnode1['eleId'] = \"1\";\nnode1['offset'] = \"0\";\nnode1['length'] = \"1800\";\nnode1['dtd'] = \"dart3.xsd\";\n"
            f"var node2 = {{}};\nnode2['text'] = \"{title}\";\nnode2['id'] = \"2\";\nnode2['rcpNo'] = \"20140829000403\";\n"
            f"node2['dcmNo'] = \"{dcm}\";\nnode2['eleId'] = \"7\";\nnode2['offset'] = \"100\";\nnode2['length'] = \"{length}\";\nnode2['dtd'] = \"dart3.xsd\";\n")


class _Fake:
    def __init__(self, section=b"<html><body><table><tr><td>a</td><td>1,000</td></tr></table></body></html>"):
        self.section, self.calls = section, []

    def fetch_toc_page(self, rcept_no, dcm_no=None):
        self.calls.append(("toc", dcm_no))
        return _PAGE if dcm_no is None else _toc(dcm_no)

    def fetch_viewer_section(self, rcept_no, **kw):
        self.calls.append(("sec", kw["dcm_no"]))
        return self.section


def test_parse_attachments_keeps_only_audit_and_review_reports_in_dcm_order():
    atts = ar.parse_attachments(_PAGE)
    assert [(a.idx, a.dcm_no, a.title, a.basis) for a in atts] == [
        (1, "4316033", "반기검토보고서", "separate"), (2, "4316034", "반기연결검토보고서", "consolidated")]


def test_note_node_is_the_longest_node_ending_with_note_title():
    from fin2.extract.html_viewer import parse_toc_tree
    n = ar.note_node(parse_toc_tree(_toc("1")))
    assert n is not None and n.text == "반기재무제표에 대한 주석"
    assert ar.note_node(parse_toc_tree(_toc("1", title="재무제표", length=300000))) is None


def test_only_wanted_bases_are_fetched_and_basis_comes_from_attachment_title(tmp_path):
    f = _Fake()
    m = ar.fetch_attachment_notes(f, "20140829000403", tmp_path, {"consolidated"})
    by = {a["idx"]: a for a in m["attachments"]}
    assert by[1]["status"] == "not_wanted" and by[2]["status"] == "saved"
    assert ("sec", "4316033") not in f.calls and ("sec", "4316034") in f.calls
    doc = (tmp_path / "20140829000403.att2.xml").read_text(encoding="utf-8")
    assert "<TITLE ATOC=\"Y\">3. 연결재무제표 주석</TITLE>" in doc and "1,000" in doc      # the node title said 'not consolidated'
    assert not (tmp_path / "20140829000403.att1.xml").exists()
    assert json.loads((tmp_path / "20140829000403.att.json").read_text(encoding="utf-8"))["wanted"] == ["consolidated"]


def test_separate_attachment_gets_separate_note_title(tmp_path):
    ar.fetch_attachment_notes(_Fake(), "20140829000403", tmp_path, {"separate"})
    assert "5. 재무제표 주석" in (tmp_path / "20140829000403.att1.xml").read_text(encoding="utf-8")


def test_no_matching_attachment_title_fetches_nothing(tmp_path):
    f = _Fake()
    f.fetch_toc_page = lambda rcept_no, dcm_no=None: (_PAGE.replace("반기연결검토보고서", "정관x")) if dcm_no is None else _toc(dcm_no)
    m = ar.fetch_attachment_notes(f, "20140829000403", tmp_path, {"consolidated"})
    assert all(a["status"] == "not_wanted" for a in m["attachments"]) and not list(tmp_path.glob("*.att?.xml"))


def test_empty_section_and_no_note_node_leave_no_file(tmp_path):
    m = ar.fetch_attachment_notes(_Fake(section=b""), "20140829000403", tmp_path, {"consolidated"})
    assert {a["idx"]: a["status"] for a in m["attachments"]}[2] == "fetch_failed"
    assert not list(tmp_path.glob("*.xml*")) or not list(tmp_path.glob("*.att?.xml"))


def test_dry_run_writes_nothing(tmp_path):
    ar.fetch_attachment_notes(_Fake(), "20140829000403", tmp_path, {"consolidated"}, write=False)
    assert list(tmp_path.iterdir()) == []


def test_switch_off(tmp_path):
    ar._R435_ATTACHMENT_FETCH = False
    try:
        assert ar.fetch_attachment_notes(_Fake(), "20140829000403", tmp_path, {"consolidated"})["attachments"] == []
    finally:
        ar._R435_ATTACHMENT_FETCH = True
