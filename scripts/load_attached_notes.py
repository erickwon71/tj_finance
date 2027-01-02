"""Load the saved attachment notes (<rcept>.att<N>.xml) of filings into note_lines (source_doc = N) - R435 step 4.

  python scripts/load_attached_notes.py --targets docs/qa/attached_note_fetch_targets_2026-12-19.csv
  python scripts/load_attached_notes.py --rcepts 20150327000866 --dry-run

Idempotent: an attachment's rows are replaced, never duplicated; body rows are not touched."""
import argparse, csv, sys
from pathlib import Path
sys.path.insert(0, ".")
from loguru import logger

from collector.attached_report import attachment_folder, load_attachment_notes
from collector.db import get_session
from fin2.verification import machine_pass_scope as mps


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--targets")
    ap.add_argument("--rcepts")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    rs = [r["rcept_no"] for r in csv.DictReader(open(a.targets, encoding="utf-8"))] if a.targets else []
    rs += [x.strip() for x in (a.rcepts or "").split(",") if x.strip()]
    rs = rs[:a.limit] if a.limit else rs
    tot = {"filings": 0, "attachments": 0, "rows": 0, "skipped": 0}
    with get_session() as s:
        for r in rs:
            src = mps._source_path(s, r)
            if not src:
                continue
            res = load_attachment_notes(s, r, attachment_folder(src))
            if a.dry_run:
                s.rollback()
            else:
                s.commit()
            n = sum(res["loaded"].values())
            if res["loaded"] or res["skipped"]:
                tot["filings"] += 1
            tot["attachments"] += len(res["loaded"]); tot["rows"] += n; tot["skipped"] += len(res["skipped"])
            print(r, res)
    print(tot, "(dry-run: rolled back)" if a.dry_run else "")
    return 0


if __name__ == "__main__":
    logger.remove()
    sys.exit(main())
