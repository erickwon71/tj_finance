# Classify the 194 open/reopened note extra_table issues (read-only).
import csv, sys, collections, re
from pathlib import Path
sys.path.insert(0, "/Users/taejin/Project/tj_finance/.claude/worktrees/camp_err_review")
from fin2.extract.report_lines import _parse_xml_file
from parser.xml.section_detector import assign_note_tables_with_titles, SEC_CONSOL_NOTE, SEC_SEP_NOTE
from fin2.extract.report_lines import note_table_retained

SP = "/private/tmp/claude-501/s/056620585042/scratchpad"
issues = [l.rstrip("\n").split("\t") for l in open(f"{SP}/extra_table_open.tsv", encoding="utf-8") if l.strip()]
db = collections.defaultdict(list)
for l in open(f"{SP}/extra_table_db_rows.tsv", encoding="utf-8"):
    p = l.rstrip("\n").split("\t")
    if len(p) >= 3 and p[0]:
        db[(p[0], p[1], p[2])].append(p)

def cell_text(el):
    return re.sub(r"\s+", "", "".join(el.itertext()))

out = []
for iid, rcept, basis, tref, path, status in issues:
    row = {"issue_id": iid, "rcept": rcept, "basis": basis, "table_ref": tref, "status": status}
    try:
        root = _parse_xml_file(Path(path))
    except Exception as e:
        row["cls"] = "load_fail"; row["note"] = str(e)[:80]; out.append(row); continue
    if root is None:
        row["cls"] = "root_none_corrupt_or_unparsed"; out.append(row); continue
    sec = assign_note_tables_with_titles(root)
    key = SEC_CONSOL_NOTE if basis == "consolidated" else SEC_SEP_NOTE
    tables = sec.get(key, [])
    n = len(tables)
    row["n_src_tables"] = n
    db_rows = db.get((rcept, basis, tref), [])
    row["db_rows"] = len(db_rows)
    if int(tref) >= n:
        row["cls"] = "index_out_of_range"; out.append(row); continue
    table, _title = tables[int(tref)]
    retained = note_table_retained(table)
    row["retained"] = retained
    src_text = cell_text(table)
    labels = [p[4] for p in db_rows]
    # DB labels: the part after the last '>' is the row label; strip annotations
    def norm(s): return re.sub(r"\s+", "", s)
    hit = 0
    for lb in labels:
        last = norm(lb.split(">")[-1])
        if last and last in src_text:
            hit += 1
    row["label_hit"] = f"{hit}/{len(labels)}"
    row["src_has_cr"] = "&cr;" in src_text or "\r" in "".join(table.itertext())
    if not retained:
        row["cls"] = "not_retained_now"
    elif labels and hit == len(labels):
        row["cls"] = "labels_all_in_source"
    elif labels and hit >= 0.8 * len(labels):
        row["cls"] = "labels_mostly_in_source"
    else:
        row["cls"] = "labels_missing_from_source"
    out.append(row)

cnt = collections.Counter(r["cls"] for r in out)
print(cnt)
with open(f"{SP}/extra_table_classified.tsv", "w", encoding="utf-8", newline="") as f:
    keys = sorted({k for r in out for k in r})
    w = csv.DictWriter(f, fieldnames=keys, delimiter="\t"); w.writeheader()
    for r in out: w.writerow(r)
