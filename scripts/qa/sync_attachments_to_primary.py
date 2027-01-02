"""R435-b: compare the attachment files (`<rcept>.att*.xml|json`) of the SD mirror with the NAS and fill the NAS.

  python scripts/qa/sync_attachments_to_primary.py                                  (read-only comparison)
  python scripts/qa/sync_attachments_to_primary.py --apply --backup-dir DIR         (copy SD -> NAS)

Nothing is deleted. An XML that differs is reported, never overwritten. A manifest is replaced only when the SD one still
holds every attachment the NAS one saved; the replaced manifest is kept in --backup-dir. XMLs go before the manifest, so an
interrupted run never leaves a manifest naming a file the NAS does not have."""
from __future__ import annotations

import argparse, filecmp, json, os, shutil, sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from collector.raw_paths import on_disk
from collector.storage_guard import BACKUP_ROOT, PRIMARY_ROOT, assert_storage


def walk(top: str) -> list[str]:
    return [os.path.join(r, f) for r, _, fs in os.walk(top) for f in fs
            if ".att" in f and f.endswith((".xml", ".json")) and not f.startswith("._")]


def saved(path: Path) -> set:
    return {(a["idx"], a["dcm_no"], a["sha1"]) for a in json.loads(path.read_text(encoding="utf-8"))["attachments"]
            if a["status"] == "saved"}


def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    shutil.copyfile(src, tmp)
    if not filecmp.cmp(src, tmp, shallow=False):
        tmp.unlink()
        raise OSError(f"copy differs from its source: {dst}")
    tmp.replace(dst)


def handle(files: list[Path], apply: bool, backup: Path | None) -> Counter:
    """One filing, XMLs first."""
    c: Counter = Counter()
    for src in sorted(files, key=lambda p: p.suffix != ".xml"):
        kind = src.suffix[1:]
        dst = on_disk(PRIMARY_ROOT / src.relative_to(BACKUP_ROOT))
        if not dst.exists():
            todo = "missing"
        elif filecmp.cmp(src, dst, shallow=False):
            c[kind, "same"] += 1
            continue
        elif kind == "json" and saved(dst) <= saved(src):
            todo = "older"
        else:
            c[kind, "CONFLICT"] += 1
            print("conflict, left alone:", dst)
            continue
        if apply:
            if todo == "older":
                backup.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dst, backup / dst.name)
            copy(src, dst)
        c[kind, todo + (" -> copied" if apply else "")] += 1
    return c


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup-dir", type=Path)
    a = ap.parse_args()
    if a.apply and not a.backup_dir:
        ap.error("--apply needs --backup-dir")
    assert_storage(require_backup=True)
    tops = [e.path for m in os.scandir(BACKUP_ROOT) if m.is_dir() for e in os.scandir(m.path) if e.is_dir()]
    groups: dict = defaultdict(list)
    with ThreadPoolExecutor(8) as ex:
        for part in ex.map(walk, tops):
            for f in part:
                groups[f.split(".att")[0]].append(Path(f))
    # a filing without a manifest is still being fetched (the manifest is written last)
    ready = [g for g in groups.values() if any(p.suffix == ".json" for p in g)]
    tot: Counter = Counter()
    with ThreadPoolExecutor(8) as ex:
        for c in ex.map(lambda g: handle(g, a.apply, a.backup_dir), ready):
            tot += c
    print("filings", len(ready), "without manifest", len(groups) - len(ready))
    for k, n in sorted(tot.items()):
        print(" ", *k, n)
    return 1 if any(k[1] == "CONFLICT" for k in tot) else 0


if __name__ == "__main__":
    sys.exit(main())
