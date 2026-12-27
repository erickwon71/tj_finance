"""Runs of one arm: plan.py <snap_dir> <group size> <task or ''> [start] [end] -> lines "<i,j,..> <slot,slot,..>".

A group holds consecutive manifest slots of one company and one task, like `vq.py runner group`."""
import json
import sys
from pathlib import Path


def plan(manifest: list[dict], size: int, task: str = "", start: int = 0, end: int = 999) -> list[list[int]]:
    out: list[list[int]] = []
    for i, m in enumerate(manifest):
        if not start <= i < end or (task and m.get("task") != task):
            continue
        last = manifest[out[-1][-1]] if out else None
        if last and len(out[-1]) < size and out[-1][-1] == i - 1 and last.get("task") == m.get("task") \
                and last["slot"].split(":")[0] == m["slot"].split(":")[0]:
            out[-1].append(i)
        else:
            out.append([i])
    return out


if __name__ == "__main__":
    man = json.loads((Path(sys.argv[1]) / "manifest.json").read_text(encoding="utf-8"))
    for g in plan(man, int(sys.argv[2]), sys.argv[3], *(int(x) for x in sys.argv[4:6])):
        print(",".join(map(str, g)), ",".join(man[i]["slot"] for i in g))
