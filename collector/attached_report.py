"""Attached audit / review report notes (R435, plan docs/plans/attached_report_notes_2026-12-19.md, step 3).

A filing whose body sends its notes to an attached report (`fin2.extract.attached_note_ref`) gets that attachment's notes
saved next to the body as `<rcept>.att<N>.xml` (a DART-style XML document with ONE note section, titled
'3. 연결재무제표 주석' / '5. 재무제표 주석', so the ordinary note reader opens it) and the list of the filing's candidate
attachments in `<rcept>.att.json`. The basis comes from the ATTACHMENT TITLE ('연결감사보고서', '반기연결검토보고서'), never
from the note node title (예림당 20140829000403: the consolidated review report's node says '반기재무제표에 대한 주석').
Nothing is loaded here; the body document is never touched."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

_R435_ATTACHMENT_FETCH = True
# an attachment that carries notes: an audit or review report of the (consolidated) statements
_REPORT_TITLE = re.compile(r"(?:감사|검토)보고서")
_NOT_REPORT = re.compile(r"감사의감사보고서|내부회계|내부감시|운영보고서|운영실태|영업보고서|정관")
_OPTION = re.compile(r"dcmNo=(\d+)\"[^>]*>(.*?)</option>", re.S)
CONS_TITLE, SEP_TITLE = "3. 연결재무제표 주석", "5. 재무제표 주석"


@dataclass
class Attachment:
    idx: int                      # 1.. in dcmNo order (stable)
    dcm_no: str
    title: str
    basis: str                    # 'consolidated' | 'separate' (from the attachment title)


def parse_attachments(main_do_html: str) -> list[Attachment]:
    """Audit / review report attachments of a filing page (`#att` list), dcmNo order."""
    sel = main_do_html[main_do_html.find('id="att"'):] if 'id="att"' in main_do_html else ""
    sel = sel[:sel.find("</select>")] if "</select>" in sel else sel
    found: dict[str, str] = {}
    for dcm, label in _OPTION.findall(sel):
        title = re.sub(r"&nbsp;|\s+", " ", re.sub(r"<[^>]+>", "", label)).strip()
        title = re.sub(r"^\d{4}\.\d{2}\.\d{2}\s*", "", title)
        t = title.replace(" ", "")
        if _REPORT_TITLE.search(t) and not _NOT_REPORT.search(t):
            found.setdefault(dcm, title)
    out = []
    for i, dcm in enumerate(sorted(found, key=int), 1):
        out.append(Attachment(i, dcm, found[dcm], "consolidated" if "연결" in found[dcm] else "separate"))
    return out


def note_node(nodes):
    """The attachment's notes node: the longest TOC node whose text ends with '주석' (spaces ignored)."""
    cand = [n for n in nodes if n.text.replace(" ", "").endswith("주석") and int(n.length or 0) > 1000]
    return max(cand, key=lambda n: int(n.length)) if cand else None


def select_attachments(atts: list[Attachment], wanted_bases: set[str]) -> list[Attachment]:
    """Attachments to fetch for the wanted bases. A wanted consolidated basis needs a title naming 연결; a wanted separate
    basis needs a title that does not (R6: nothing is guessed from the note node)."""
    return [a for a in atts if a.basis in wanted_bases]


def fetch_attachment_notes(scraper, rcept_no: str, folder: Path, wanted_bases: set[str], *, write: bool = True) -> dict:
    """Fetch the wanted attachments' notes and write them into `folder`. Returns the manifest (also written as
    `<rcept>.att.json`): {"rcept_no", "attachments": [{idx, dcm_no, title, basis, status, path, node, length, sha1}]}.
    status: saved | not_wanted | no_note_node | fetch_failed. A failure leaves nothing half-written."""
    from fin2.extract.html_viewer import parse_toc_tree
    from fin2.extract.viewer_xml import build_document
    manifest = {"rcept_no": rcept_no, "wanted": sorted(wanted_bases), "attachments": []}
    if not _R435_ATTACHMENT_FETCH:
        return manifest
    page = scraper.fetch_toc_page(rcept_no)
    atts = parse_attachments(page or "")
    chosen = {a.dcm_no for a in select_attachments(atts, wanted_bases)}
    for a in atts:
        rec = {**asdict(a), "status": "not_wanted", "path": None, "node": None, "length": None, "sha1": None}
        manifest["attachments"].append(rec)
        if a.dcm_no not in chosen:
            continue
        toc = scraper.fetch_toc_page(rcept_no, dcm_no=a.dcm_no)
        node = note_node(parse_toc_tree(toc or ""))
        if node is None:
            rec["status"] = "no_note_node"
            continue
        raw = scraper.fetch_viewer_section(rcept_no, dcm_no=node.dcm_no, ele_id=node.ele_id, offset=node.offset,
                                           length=node.length, dtd=node.dtd)
        if not raw:
            rec["status"] = "fetch_failed"
            continue
        title = CONS_TITLE if a.basis == "consolidated" else SEP_TITLE
        doc = build_document([(title, raw)], fix_basis=False)
        path = folder / f"{rcept_no}.att{a.idx}.xml"
        rec.update(status="saved", path=str(path), node=node.text, length=int(node.length), sha1=hashlib.sha1(doc).hexdigest())
        if write:
            tmp = path.with_suffix(".xml.part")
            tmp.write_bytes(doc)
            tmp.replace(path)
    if write:
        (folder / f"{rcept_no}.att.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def load_attachment_notes(session, rcept_no: str, folder: Path) -> dict:
    """Load the saved attachment notes of one filing into note_lines / report_tables (R435 step 4).

    `source_doc` = the attachment number; the rows carry the BODY filing's rcept_no. An attachment whose basis the body
    document already carries itself is not loaded (and its old rows are removed): the same note never sits twice. Printed
    values only (R0-2), no layer-3 correction here. Returns {"loaded": {idx: rows}, "skipped": {idx: reason}}."""
    from sqlalchemy import text
    from fin2.extract.report_lines import extract_report_lines, store_attachment_report_tables, store_note_lines

    out: dict = {"loaded": {}, "skipped": {}}
    mf = folder / f"{rcept_no}.att.json"
    if not mf.exists():
        return out
    meta = session.execute(text("SELECT corp_code, fiscal_year, fiscal_period FROM filings WHERE rcept_no = :r"),
                           {"r": rcept_no}).first()
    if meta is None:
        return out
    body_bases = {r[0] for r in session.execute(text(
        "SELECT DISTINCT basis FROM note_lines WHERE rcept_no = :r AND source_doc IS NULL"), {"r": rcept_no})}
    for a in json.loads(mf.read_text(encoding="utf-8"))["attachments"]:
        if a["status"] != "saved":
            continue
        idx, path = int(a["idx"]), folder / f"{rcept_no}.att{a['idx']}.xml"
        if a["basis"] in body_bases:
            store_note_lines(session, rcept_no, [], source_doc=idx)
            out["skipped"][idx] = "body_has_basis"
            continue
        if not path.exists():
            out["skipped"][idx] = "file_missing"
            continue
        lines = extract_report_lines(str(path), rcept_no=rcept_no, corp_code=meta[0], report_fiscal_year=meta[1],
                                     report_fiscal_period=meta[2], include_notes=True)
        out["loaded"][idx] = store_note_lines(session, rcept_no, lines, source_doc=idx)
        store_attachment_report_tables(session, rcept_no, lines, idx)
    return out
