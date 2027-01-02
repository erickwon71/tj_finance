"""Fetch the notes of the attached audit/review reports of filings that send their notes to them (R435, step 3).

  python scripts/collect_attached_reports.py --targets docs/qa/attached_note_fetch_targets_2026-12-19.csv --limit 5 --out-dir DIR
  python scripts/collect_attached_reports.py --rcepts 20150327000866,20140829000403 --bases consolidated,separate

--out-dir writes into that directory instead of the filing's folder (trial runs). Without --out-dir the files go next to the
body document (raw_report, primary volume only: collector.viewer_source.viewer_write_blocked)."""
import argparse, csv, sys
from pathlib import Path
sys.path.insert(0, ".")
from loguru import logger
from sqlalchemy import text

from collector.attached_report import attachment_folder, fetch_attachment_notes, mirror_attachments
from collector.db import engine
from collector.legacy_downloader import LegacyDartScraper
from collector.viewer_source import viewer_write_blocked
from fin2.verification import machine_pass_scope as mps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets")
    ap.add_argument("--rcepts")
    ap.add_argument("--bases", default="consolidated,separate")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out-dir")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    jobs: list[tuple[str, set[str]]] = []
    if a.targets:
        for r in csv.DictReader(open(a.targets, encoding="utf-8")):
            jobs.append((r["rcept_no"], set(r["bases"].split("+"))))
    for r in (a.rcepts or "").split(","):
        if r.strip():
            jobs.append((r.strip(), set(a.bases.split(","))))
    if a.limit:
        jobs = jobs[:a.limit]
    if not a.out_dir and not a.dry_run:
        why = viewer_write_blocked()
        if why:
            print("write blocked:", why); return 2
    scraper = LegacyDartScraper()
    with engine.connect() as c:
        for rcept, bases in jobs:
            folder = Path(a.out_dir) if a.out_dir else None
            if folder is None:
                src = mps._source_path(c, rcept)
                folder = attachment_folder(src) if src else None      # R435-b: the NAS, not the SD mirror
            if folder is None:
                print(rcept, "no source folder"); continue
            m = fetch_attachment_notes(scraper, rcept, folder, bases, write=not a.dry_run)
            if not a.dry_run:
                mirror_attachments(folder, rcept)
            print(rcept, sorted(bases), [(x["idx"], x["title"], x["basis"], x["status"], x["length"]) for x in m["attachments"]])
    return 0


if __name__ == "__main__":
    logger.remove()
    sys.exit(main())
