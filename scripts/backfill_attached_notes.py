"""Retroactive pass of R435 step 5: detect (and, on the primary volume, fetch + load) the attached-report notes of every
active filing of fiscal year 2014+ whose body has no consolidated note row.

  python scripts/backfill_attached_notes.py --detect-only --shard 0 --shards 8 --out DIR/found_0.csv     (read-only)
  python scripts/backfill_attached_notes.py --since 20140101                                                (fetch + load; main repo)

Resumable (`<rcept>.att.json` marks done filings). Corps are taken in chunks of 40; failures are isolated per filing."""
import argparse, csv, sys
sys.path.insert(0, ".")
from loguru import logger
from sqlalchemy import text

from collector.attached_report import sync_attached_notes
from collector.db import get_session


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="20140101")
    ap.add_argument("--detect-only", action="store_true")
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--out")
    ap.add_argument("--limit-corps", type=int, default=0)
    ap.add_argument("--rcept-file", help="only these filings (one rcept_no per line)")
    a = ap.parse_args()
    rcepts = open(a.rcept_file, encoding="utf-8").read().split() if a.rcept_file else None
    with get_session() as s:
        corps = [r[0] for r in s.execute(text(
            "SELECT DISTINCT f.corp_code FROM filings f JOIN corporations c USING (corp_code) "
            "WHERE c.is_active AND f.fiscal_year >= 2014 AND f.rcept_no >= :s "
            "AND (CAST(:only AS text[]) IS NULL OR f.rcept_no = ANY(CAST(:only AS text[]))) ORDER BY 1"),
            {"s": a.since, "only": rcepts})]
    corps = corps[a.shard::a.shards]
    corps = corps[:a.limit_corps] if a.limit_corps else corps
    tot = {"candidates": 0, "triggered": 0, "fetched": 0, "loaded_filings": 0, "rows": 0, "errors": 0}
    found: list = []
    for i in range(0, len(corps), 40):
        r = sync_attached_notes(corps[i:i + 40], since=a.since, detect_only=a.detect_only, found=found, rcepts=rcepts)
        if r.get("blocked"):
            print("blocked:", r["blocked"]); return 2
        for k in tot:
            tot[k] += r[k]
        print(f"[{a.shard}] corps {i + len(corps[i:i + 40])}/{len(corps)}", tot, flush=True)
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["rcept_no", "bases", "first_trigger_text"]); w.writerows(found)
    print("done", tot)
    return 0


if __name__ == "__main__":
    logger.remove()
    sys.exit(main())
