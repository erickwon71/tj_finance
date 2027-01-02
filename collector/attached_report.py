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
# R487: a manifest that saved one basis does not close the other one
_R487_FETCH_MISSING_BASIS = True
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
    status: saved | not_wanted | no_note_node | fetch_failed. A failure leaves nothing half-written.

    R487: when the folder already has a manifest (a basis was missing from it), its attachments keep their number (it is
    `note_lines.source_doc`) and the saved ones are neither fetched nor rewritten; a newly listed one gets the next number."""
    from fin2.extract.html_viewer import parse_toc_tree
    from fin2.extract.viewer_xml import build_document
    from datetime import datetime
    manifest = {"rcept_no": rcept_no, "wanted": sorted(wanted_bases), "attachments": [],
                "fetched_at": datetime.now().isoformat(timespec="seconds")}
    if not _R435_ATTACHMENT_FETCH:
        return manifest
    page = scraper.fetch_toc_page(rcept_no)
    atts = parse_attachments(page or "")
    old = _read_manifest(folder / f"{rcept_no}.att.json") if _R487_FETCH_MISSING_BASIS else None
    known = {r["dcm_no"]: r for r in (old or {}).get("attachments", []) if r.get("dcm_no")}
    if known:
        last = max(int(r["idx"]) for r in known.values())
        for a in atts:
            if a.dcm_no in known:
                a.idx = int(known[a.dcm_no]["idx"])
            else:
                last += 1
                a.idx = last
        listed = {a.dcm_no for a in atts}
        manifest["wanted"] = sorted(wanted_bases | set(old.get("wanted") or []))
        # saved earlier but not listed by DART now: the file is still the source of loaded rows
        manifest["attachments"] += [r for d, r in known.items() if d not in listed and r.get("status") == "saved"]
    chosen = {a.dcm_no for a in select_attachments(atts, wanted_bases)}
    for a in atts:
        prev = known.get(a.dcm_no)
        if prev and prev.get("status") == "saved" and (folder / f"{rcept_no}.att{a.idx}.xml").exists():
            manifest["attachments"].append(prev)
            continue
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
        if not any(l.statement == "note" for l in lines):
            out["skipped"][idx] = "zero_rows"            # R489: a reading failure must not wipe the loaded rows
            continue
        out["loaded"][idx] = store_note_lines(session, rcept_no, lines, source_doc=idx)
        store_attachment_report_tables(session, rcept_no, lines, idx)
    return out


# ── daily / backfill driver (R435 step 5) ───────────────────────────────────────────────────────────────────────
_NODE = re.compile(r">([^<>]{12,400})<")
RETRY_DAYS = 14          # an attachment DART has not listed yet is looked for again for two weeks after the filing

_CANDIDATES_SQL = """
SELECT f.rcept_no
  FROM filings f
 WHERE f.corp_code = ANY(:corps) AND f.fiscal_year >= 2014 AND f.rcept_no >= :since
   AND NOT EXISTS (SELECT 1 FROM note_lines n WHERE n.rcept_no = f.rcept_no AND n.source_doc IS NULL
                      AND n.basis = 'consolidated')
 ORDER BY f.rcept_no"""


def body_attached_refs(path: str):
    """Trigger sentences (R435 step 2) of one body document."""
    from fin2.extract.attached_note_ref import find_attached_note_refs
    raw = Path(path).read_bytes()
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("cp949", errors="ignore")
    if "첨부" not in s and "별첨" not in s:
        return []
    return find_attached_note_refs(m.group(1) for m in _NODE.finditer(s))


def attachment_folder(source_path: str) -> Path:
    """Folder on the PRIMARY storage (NAS) where the attachments of a body document live (R435-b). `source_path` may be the
    SD mirror copy (`machine_pass_scope._source_path` prefers it for reading): writing next to it left the attachments on
    the SD card only, and the mirror runs NAS -> SD, so nothing ever brought them back (199 files, 2027-01-01/02)."""
    from collector.raw_paths import on_disk
    from collector.storage_guard import BACKUP_ROOT, PRIMARY_ROOT
    p = Path(source_path)
    if p.is_relative_to(BACKUP_ROOT):
        p = PRIMARY_ROOT / p.relative_to(BACKUP_ROOT)
    return on_disk(p).parent


def mirror_attachments(folder: Path, rcept_no: str) -> int:
    """Copy the attachments of one filing from the primary folder to the SD mirror; returns the files copied. The daily
    mirror lists `download_tasks` only, so it never sees them. Non-fatal: `sync_storage_mirror.py --full` catches up."""
    import shutil
    from loguru import logger
    from collector.storage_guard import BACKUP_ROOT, PRIMARY_ROOT
    if not folder.is_relative_to(PRIMARY_ROOT) or not BACKUP_ROOT.is_dir():
        return 0
    n = 0
    try:
        dst = BACKUP_ROOT / folder.relative_to(PRIMARY_ROOT)
        dst.mkdir(parents=True, exist_ok=True)
        for f in sorted(folder.glob(f"{rcept_no}.att*")):
            if f.suffix not in (".xml", ".json"):
                continue
            tmp = dst / (f.name + ".part")
            shutil.copy2(f, tmp)
            tmp.replace(dst / f.name)
            n += 1
    except OSError as exc:
        logger.warning(f"[attached] {rcept_no} SD 미러 복사 실패(비치명적): {exc}")
    return n


def _read_manifest(path: Path) -> Optional[dict]:
    """The saved manifest, or None when there is none or it cannot be read."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _needs_fetch(manifest_path: Path, rcept_no: str, today, need: set[str] = frozenset()) -> bool:
    """No manifest yet -> fetch. A manifest that saved something is final, unless a basis in `need` was not asked for then
    and one of its attachments is listed (R487: 'not_wanted' = never tried). One that found nothing is looked at again
    only while the filing is younger than RETRY_DAYS (the attachment may be listed late)."""
    m = _read_manifest(manifest_path)
    if m is None:
        return True
    if _R487_FETCH_MISSING_BASIS and any(a.get("status") == "not_wanted" and a.get("basis") in need
                                         for a in m.get("attachments", [])):
        return True
    if any(a.get("status") == "saved" for a in m.get("attachments", [])):
        return False
    from datetime import datetime
    try:
        age = (today - datetime.strptime(rcept_no[:8], "%Y%m%d").date()).days
    except ValueError:
        return False
    return age <= RETRY_DAYS


def sync_attached_notes(corps: list[str], *, since: str, scraper=None, limit: int = 0, detect_only: bool = False,
                        found: list | None = None, rcepts: list[str] | None = None) -> dict:
    """Detect, fetch and load attached-report notes for the filings of `corps` received on/after `since` (YYYYMMDD);
    `rcepts` narrows them to the given filings.
    `detect_only` lists the triggered filings (into `found`) without fetching or loading. Non-fatal per filing. Returns {"candidates", "triggered", "fetched", "loaded_filings", "rows", "errors", "blocked"}."""
    from datetime import date
    from loguru import logger
    from sqlalchemy import text
    from collector.db import get_session
    from collector.viewer_source import viewer_write_blocked
    from fin2.extract.attached_note_ref import bases_to_fetch
    from fin2.verification import machine_pass_scope as mps

    out = {"candidates": 0, "triggered": 0, "fetched": 0, "loaded_filings": 0, "rows": 0, "errors": 0, "blocked": None}
    if not _R435_ATTACHMENT_FETCH or not corps:
        return out
    why = None if detect_only else viewer_write_blocked()
    if why:
        out["blocked"] = why
        return out
    today = date.today()
    with get_session() as s:
        cands = [r[0] for r in s.execute(text(_CANDIDATES_SQL), {"corps": list(corps), "since": since})]
        if rcepts is not None:
            only = set(rcepts)
            cands = [r for r in cands if r in only]
        out["candidates"] = len(cands)
        for rcept in (cands[:limit] if limit else cands):
            try:
                src = mps._source_path(s, rcept)
                if not src:
                    continue
                refs = body_attached_refs(src)
                if not refs:
                    continue
                rows = dict(s.execute(text("SELECT basis, count(*) FROM note_lines WHERE rcept_no = :r AND source_doc IS NULL "
                                           "GROUP BY basis"), {"r": rcept}).all())
                need = bases_to_fetch(refs, rows)
                if not need:
                    continue
                out["triggered"] += 1
                if detect_only:
                    if found is not None:
                        found.append((rcept, "+".join(sorted(need)), refs[0].text[:120]))
                    continue
                folder = attachment_folder(src)
                if not _needs_fetch(folder / f"{rcept}.att.json", rcept, today, need):
                    res = load_attachment_notes(s, rcept, folder)             # files already saved: (re)load only
                else:
                    if scraper is None:
                        from collector.legacy_downloader import LegacyDartScraper
                        scraper = LegacyDartScraper()
                    fetch_attachment_notes(scraper, rcept, folder, need)
                    mirror_attachments(folder, rcept)
                    out["fetched"] += 1
                    res = load_attachment_notes(s, rcept, folder)
                if res["loaded"]:
                    out["loaded_filings"] += 1
                    out["rows"] += sum(res["loaded"].values())
                s.commit()
            except Exception as exc:  # noqa: BLE001
                s.rollback()
                out["errors"] += 1
                logger.warning(f"[attached] {rcept} 실패(비치명적): {type(exc).__name__}: {exc}")
    return out
