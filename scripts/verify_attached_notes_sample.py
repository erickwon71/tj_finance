"""R435 step 6 - sample check of the attachment notes in note_lines against their source.
  A. DB cell vs saved attachment file: the printed value text and the row label of a random cell must occur in the file.
  B. saved file vs DART now (read-only, --live N): re-fetch N attachments, compare the sha1 with the manifest.
Usage: python scripts/verify_attached_notes_sample.py --cells 2000 --live 20 --seed 7"""
import argparse, hashlib, json, random, re, sys
from pathlib import Path
sys.path.insert(0, ".")
from loguru import logger
from sqlalchemy import text

from collector.db import get_session
from fin2.verification import machine_pass_scope as mps

NORM = re.compile(r"[\s\xa0\u3000]+")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cells", type=int, default=2000)
    ap.add_argument("--live", type=int, default=0)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    res = {"cells": 0, "value_found": 0, "label_found": 0, "missing": [], "live": 0, "live_same": 0, "live_diff": []}
    with get_session() as s:
        atts = [(r[0], r[1]) for r in s.execute(text("SELECT DISTINCT rcept_no, source_doc FROM note_lines WHERE source_doc IS NOT NULL"))]
        per = max(1, a.cells // len(atts))
        cache = {}
        for rcept, sd in atts:
            src = mps._source_path(s, rcept)
            f = Path(src).parent / f"{rcept}.att{sd}.xml"
            if not f.exists():
                res["missing"].append(f"{rcept}.att{sd}: file missing"); continue
            raw = f.read_bytes()
            body = NORM.sub("", (raw.decode("utf-8", "ignore") if True else ""))
            ids = [r[0] for r in s.execute(text("SELECT id FROM note_lines WHERE rcept_no=:r AND source_doc=:d AND value_raw IS NOT NULL "
                                                "AND value_raw <> '' ORDER BY id"), {"r": rcept, "d": sd})]
            for i in rnd.sample(ids, min(per, len(ids))):
                lab, vr = s.execute(text("SELECT label_raw, value_raw FROM note_lines WHERE id=:i"), {"i": i}).one()
                res["cells"] += 1
                v = NORM.sub("", vr)
                res["value_found"] += v in body
                res["label_found"] += (not lab) or NORM.sub("", lab.split(">")[-1])[:20] in body      # label_raw is a '>'-joined path
                if v not in body and len(res["missing"]) < 30:
                    res["missing"].append(f"{rcept}.att{sd} value {vr!r}")
            cache[(rcept, sd)] = f
        if a.live:
            from collector.legacy_downloader import LegacyDartScraper
            from collector.attached_report import fetch_attachment_notes
            sc = LegacyDartScraper()
            for rcept in rnd.sample(sorted({r for r, _ in atts}), min(a.live, len({r for r, _ in atts}))):
                folder = Path(mps._source_path(s, rcept)).parent
                saved = json.loads((folder / f"{rcept}.att.json").read_text(encoding="utf-8"))
                want = {x["basis"] for x in saved["attachments"] if x["status"] == "saved"}
                now = fetch_attachment_notes(sc, rcept, folder, want, write=False)
                old = {x["idx"]: x["sha1"] for x in saved["attachments"] if x["status"] == "saved"}
                new = {x["idx"]: x["sha1"] for x in now["attachments"] if x["status"] == "saved"}
                for idx, h in old.items():
                    res["live"] += 1
                    if new.get(idx) == h:
                        res["live_same"] += 1
                    else:
                        res["live_diff"].append(f"{rcept}.att{idx}")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    logger.remove()
    sys.exit(main())
