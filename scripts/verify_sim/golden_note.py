"""Known-answer samples for the note full comparison (order 0011).

  golden_note.py pick  <golden.json>              choose 24 filings from the DB (12 correct, 12 with an error)
  golden_note.py build <golden.json> <snap_dir>   freeze them as a verify_sim snapshot

The DB is only read (default_transaction_read_only=on). An error is planted IN THE SNAPSHOT ONLY, in one of the 8
tables the reviewer is shown, with a type seen in the note campaign: a prior-period row mixed into a table, a row
missing, a table of another filing mixed in, a wrong value. Every planted error must show up in the current machine
comparison against the source XML, so it is a real difference from the source. A correct sample is an unchanged
filing that passed and is clean in the current comparison. The first 3 samples are correct ones: stage 1 runs only
those, to compare cost (order 0011 item 8).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"     # before the engine connects
if Path(__file__).resolve().parent.name == "verify_sim":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ERROR_TYPES = ("prior_row", "missing_row", "extra_table", "value_mismatch")
EACH_ERROR, N_OK, STAGE1 = 3, 12, 3
ROW_KEYS = ("basis", "table_seq", "row_order", "col_index", "label_raw", "col_label", "value_won", "adecimal",
            "value_raw", "header_hint")

ROWS_SQL = f"""SELECT {', '.join(ROW_KEYS)} FROM note_lines
WHERE rcept_no = :r AND source_doc IS NULL ORDER BY basis, table_seq, row_order, col_index"""

# passed note filings, alone in their slot, that never had a note issue
CANDIDATE_SQL = """
SELECT pf.rcept_no, pf.corp_code, pf.fiscal_year, pf.fiscal_period
FROM verification.scope_progress_filings pf
JOIN verification.scope_loads l ON l.rcept_no = pf.rcept_no AND l.scope = pf.scope
JOIN verification.scope_machine_checks mc ON mc.rcept_no = pf.rcept_no AND mc.scope = pf.scope
WHERE pf.scope = 'note' AND pf.status = 'passed' AND mc.load_seq = l.load_seq AND mc.verdict = 'clean'
  AND pf.fiscal_year = :year
  AND NOT EXISTS (SELECT 1 FROM verification.issues i WHERE i.scope = 'note' AND i.rcept_no = pf.rcept_no)
  AND (SELECT count(*) FROM verification.scope_progress_filings o WHERE o.scope = 'note'
        AND o.corp_code = pf.corp_code AND o.fiscal_year = pf.fiscal_year
        AND o.fiscal_period = pf.fiscal_period) = 1
ORDER BY md5(pf.rcept_no) LIMIT :n"""

DONOR_SQL = """SELECT rcept_no FROM verification.scope_progress_filings
WHERE scope = 'note' AND status = 'passed' AND corp_code = :c AND fiscal_year <> :y
ORDER BY md5(rcept_no) LIMIT 4"""


def _order(*parts) -> str:
    return hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()


def _table(rows: list[dict], basis, seq) -> list[dict]:
    return [r for r in rows if r["basis"] == basis and r["table_seq"] == seq]


def _inner(label) -> str:
    return "".join(str(label or "").split(">")[-1].split())


def swap_digits(value: int, scale: int) -> int | None:
    """Two neighbouring digits of the printed number swapped (a hard one to see); `scale` = won per printed unit."""
    if value % scale:
        return None
    s = str(abs(value) // scale)
    if len(s) < 5:
        return None
    for i in range(1, len(s) - 1):
        if s[i] != s[i + 1]:
            w = int(s[:i] + s[i + 1] + s[i] + s[i + 2:]) * scale
            return w if value > 0 else -w
    return None


def plant(rows: list[dict], error: dict | None, donor: list[dict] | None = None) -> list[dict]:
    """The filing's rows with the error (a copy; the input is not changed)."""
    if not error:
        return rows
    kind, key = error["type"], (error["basis"], error["table_seq"])

    def here(r):
        return (r["basis"], r["table_seq"]) == key
    if kind == "value_mismatch":
        cell = (error["row_order"], error["col_index"])
        out = [{**r, "value_won": error["db_value"]} if here(r) and (r["row_order"], r["col_index"]) == cell else r
               for r in rows]
        if sum(a is not b for a, b in zip(rows, out)) != 1:
            raise ValueError(f"planted cell not found: {error}")
    elif kind == "missing_row":
        out = [r for r in rows if not (here(r) and r["row_order"] == error["row_order"])]
        if len(out) == len(rows):
            raise ValueError(f"planted row not found: {error}")
    elif kind == "prior_row":
        if not _table(rows, *key):
            raise ValueError(f"planted table not found: {error}")
        out = rows + [dict(c) for c in error["cells"]]
    else:                                   # extra_table: another filing's table takes the place of this one
        if not donor:
            raise ValueError(f"donor table not found: {error}")
        out = [r for r in rows if not here(r)]
        out += [{**r, "basis": key[0], "table_seq": key[1]} for r in donor]
    return sorted(out, key=lambda r: (str(r["basis"]), r["table_seq"], r["row_order"], r["col_index"]))


class Filing:
    """One filing read once: its note rows, the 8 tables a reviewer is shown, the parsed source."""

    def __init__(self, conn, rcept: str):
        from sqlalchemy import text

        from fin2.verification import machine_note as mn
        from fin2.verification import machine_pass_scope as mps
        from fin2.verification import scope_review as sr
        self.rcept = rcept
        self.rows = [dict(r) for r in conn.execute(text(ROWS_SQL), {"r": rcept}).mappings()]
        self.tables = sr.note_tables(rcept)
        self.shown = sr.sample(self.tables, sr.AUDIT_NOTE_TABLES, rcept)
        self.path = mps._source_path(conn, rcept)
        self.src, self.found = mn.load_source_tables(self.path) if self.path else ([], False)

    def compare(self, rows: list[dict]):
        from fin2.verification import machine_note as mn
        return mn.compare(mn.tables_from_rows([SimpleNamespace(**r) for r in rows]), self.src, self.found,
                          max_findings=None)

    def real_difference(self, error: dict, donor=None) -> bool:
        res = self.compare(plant(self.rows, error, donor))
        return any((f["basis"], f["table_seq"]) == (error["basis"] or "", error["table_seq"]) for f in res.findings)


def _pick_rows(f: Filing):
    """(table, row_order, cells) of shown rows that can carry an error, in a fixed pseudo-random order: the label
    is unique in its table, the amounts are plain, the row is within the printed part of `show`."""
    from fin2.verification import scope_review as sr
    out = []
    for t in f.shown:
        rows = _table(f.rows, t["basis"], t["table_seq"])
        orders = sorted({r["row_order"] for r in rows})
        labels = [_inner(next(r["label_raw"] for r in rows if r["row_order"] == o)) for o in orders]
        for i, o in enumerate(orders[1:sr.MAX_ROWS_SHOWN - 1], 1):
            cells = [r for r in rows if r["row_order"] == o]
            amounts = [c for c in cells if c["value_raw"] is None and abs(c["value_won"] or 0) >= 10_000]
            if len(orders) >= 4 and amounts and labels[i] and labels.count(labels[i]) == 1:
                out.append((t, o, cells))
    return sorted(out, key=lambda x: _order(f.rcept, x[0]["table_seq"], x[1]))


def _error(kind: str, t: dict, label: str, **kw) -> dict:
    return {"type": kind, "basis": t["basis"], "table_seq": t["table_seq"], "label": label, **kw}


def make_value_error(f: Filing) -> dict | None:
    from fin2.verification import scope_review as sr
    for t, o, cells in _pick_rows(f)[:30]:
        for c in cells[:sr.MAX_COLS_SHOWN]:
            if c["value_raw"] is not None or not c["value_won"]:
                continue
            bad = swap_digits(c["value_won"], 10 ** max(-(c["adecimal"] or 0), 0))
            if bad is None:
                continue
            e = _error("value_mismatch", t, c["label_raw"], row_order=o, col_index=c["col_index"], db_value=bad,
                       source_value=c["value_won"])
            if f.real_difference(e):
                return e
    return None


def make_missing_row(f: Filing) -> dict | None:
    for t, o, cells in _pick_rows(f)[:30]:
        e = _error("missing_row", t, cells[0]["label_raw"], row_order=o)
        if f.real_difference(e):
            return e
    return None


def make_prior_row(f: Filing) -> dict | None:
    """A row of the table's printed prior-period block, stored below the current rows (the R411 leak)."""
    from fin2.verification import machine_biz as mb
    from fin2.verification import machine_note as mn
    from fin2.verification import scope_review as sr
    if not f.path:
        return None
    grids = []
    for tb in mb.parse_source_root(f.path).iter("table"):
        grid = mb._own_grid(tb, clean=mn._clean, copies=False)
        prior = mn._prior_block_rows(grid)
        if prior:
            grids.append((grid, prior))
    for t, o, cells in _pick_rows(f):
        rows = _table(f.rows, t["basis"], t["table_seq"])
        last = max(r["row_order"] for r in rows)
        if len({r["row_order"] for r in rows}) >= sr.MAX_ROWS_SHOWN or any(c["value_raw"] is not None for c in cells):
            continue
        scales = [10 ** max(-(c["adecimal"] or 0), 0) for c in cells]
        printed = [(c["value_won"] or 0) // s for c, s in zip(cells, scales)]
        label = _inner(cells[0]["label_raw"])
        for grid, prior in grids:
            current = {mn._read_source_cell(x) for i, r in enumerate(grid) if i not in prior for x in r if x}
            if not all(p in current for p in printed if p):
                continue                                            # not the source table of this DB table
            for i in sorted(prior):
                if not any(_inner(x) == label for x in grid[i][:3] if x):
                    continue
                values = [v for v in (mn._read_source_cell(x) for x in grid[i] if x) if v is not None]
                if len(values) != len(cells) or values == printed:
                    continue
                e = _error("prior_row", t, cells[0]["label_raw"],
                           cells=[{**c, "row_order": last + 1, "value_won": v * s}
                                  for c, v, s in zip(cells, values, scales)])
                if f.real_difference(e):
                    return e
    return None


def donor_rows(conn, rcept: str, basis, seq) -> list[dict]:
    from sqlalchemy import text
    return _table([dict(r) for r in conn.execute(text(ROWS_SQL), {"r": rcept}).mappings()], basis, seq)


def make_extra_table(conn, f: Filing, corp: str, year: int) -> dict | None:
    """A table of the same company's filing of another year whose amounts are printed nowhere in this filing."""
    from sqlalchemy import text

    from fin2.verification import scope_review as sr
    mine = {abs(v) for s in f.src for v in s.alt_values} | {abs(s) for st in f.src for s in st.prior_valueset}
    for (rcept,) in conn.execute(text(DONOR_SQL), {"c": corp, "y": year}).fetchall():
        other = Filing(conn, rcept)
        for d in sorted(other.tables, key=lambda x: _order(f.rcept, x["table_seq"])):
            rows = _table(other.rows, d["basis"], d["table_seq"])
            amounts = [abs(r["value_won"]) // 10 ** max(-(r["adecimal"] or 0), 0) for r in rows if r["value_won"]]
            if not 4 <= len(amounts) <= 60 or any(v in mine for v in amounts):
                continue
            for t in sorted(f.shown, key=lambda x: _order(rcept, x["table_seq"])):
                if t["basis"] != d["basis"]:
                    continue
                e = _error("extra_table", t, "", from_rcept=rcept, from_table_seq=d["table_seq"],
                           from_header=d["header"])
                if f.real_difference(e, rows):
                    return e
    return None


def pick(conn) -> list[dict]:
    from sqlalchemy import text
    years = [r[0] for r in conn.execute(text(
        "SELECT DISTINCT fiscal_year FROM verification.scope_progress WHERE scope = 'note' AND fiscal_year >= 2014 "
        "ORDER BY 1")).fetchall()]
    pools = {y: [dict(r) for r in conn.execute(text(CANDIDATE_SQL), {"year": y, "n": 60}).mappings()] for y in years}
    used: set[str] = set()

    def take(start: int, make) -> dict | None:
        """A filing of year number `start` (else of the following years) on which `make` succeeds; one sample per
        company. Each sample has its own start year, so errors and correct ones cover the same years."""
        for k in range(len(years)):
            for r in pools[years[(start + k) % len(years)]][:25]:
                if r["corp_code"] in used:
                    continue
                f = Filing(conn, r["rcept_no"])
                if not f.found or not f.shown or f.compare(f.rows).verdict != "clean":
                    continue
                error = make(r, f)
                if error is False:
                    continue
                used.add(r["corp_code"])
                return {"task": "note", "answer": "error" if error else "ok", "error": error or None,
                        "slot": f"{r['corp_code']}:{r['fiscal_year']}:{r['fiscal_period']}", "rcept_no": r["rcept_no"]}
        return None

    makers = {"value_mismatch": lambda r, f: make_value_error(f) or False,
              "missing_row": lambda r, f: make_missing_row(f) or False,
              "prior_row": lambda r, f: make_prior_row(f) or False,
              "extra_table": lambda r, f: make_extra_table(conn, f, r["corp_code"], r["fiscal_year"]) or False}
    errors, oks = [], []
    for i, kind in enumerate(ERROR_TYPES * EACH_ERROR):
        if (s := take(i, makers[kind])) is None:
            raise SystemExit(f"no filing can carry {kind}")
        errors.append(s)
        print(kind, s["slot"], flush=True)
    for i in range(N_OK):
        if (s := take(i + 1, lambda r, f: None)) is None:
            raise SystemExit("not enough correct filings")
        oks.append(s)
        print("ok", s["slot"], flush=True)
    first = oks[1::4][:STAGE1]                  # spread over the years, not the three oldest
    rest = sorted(errors + [s for s in oks if s not in first], key=lambda s: _order("order", s["rcept_no"]))
    return first + rest


def build(conn, samples: list[dict], snap: Path) -> None:
    from fin2.verification import machine_note as mn
    from fin2.verification import scope_review as sr
    snap.mkdir(parents=True, exist_ok=True)
    manifest = []
    for n, s in enumerate(samples):
        f = Filing(conn, s["rcept_no"])
        clean = f.compare(f.rows)
        if clean.verdict != "clean":
            raise SystemExit(f"{s['slot']}: no longer machine clean - pick the samples again")
        e = s["error"]
        donor = donor_rows(conn, e["from_rcept"], e["basis"], e["from_table_seq"]) \
            if e and e["type"] == "extra_table" else None
        rows = plant(f.rows, e, donor)
        given = []
        for t in f.shown:
            if donor and (t["basis"], t["table_seq"]) == (e["basis"], e["table_seq"]):
                t = {**t, "header": e["from_header"]}
            cells = sorted(_table(rows, t["basis"], t["table_seq"]), key=lambda r: (r["row_order"], r["col_index"]))
            given.append((t, [(r["row_order"], r["col_index"], r["label_raw"], r["col_label"], r["value_raw"],
                               r["value_won"], r["header_hint"]) for r in cells]))
        d = sr.slot_detail("note", sr.Slot.parse(s["slot"]))
        # the slot as a reviewer gets it: claimed, drawn for the audit, nothing judged yet
        d["slot"].update(status="in_progress", claimed_by="camp_run")
        d["open_issues"] = []
        for x in d["filings"]:
            x.update(status="pending", machine_verdict="clean", machine_current=True, machine_audit=True,
                     machine_counts=dict(clean.counts), machine_tool=mn.TOOL_VERSION, reason="audit", is_target=True)
        shown = sr.render("note", sr.Slot.parse(s["slot"]), detail=d,
                          note_data={s["rcept_no"]: (len(f.tables), given)})
        sd = snap / s["slot"].replace(":", "_")
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "detail.json").write_text(json.dumps({"scope": "note", "rcept": s["rcept_no"], "show": shown},
                                                   ensure_ascii=False), encoding="utf-8")
        manifest.append({"task": "note", "slot": s["slot"]})        # no answer in here
        print(n, s["answer"], s["slot"], flush=True)
    (snap / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> None:
    from collector.db import engine
    with engine.connect() as conn:
        if sys.argv[1] == "pick":
            Path(sys.argv[2]).write_text(json.dumps(pick(conn), ensure_ascii=False, indent=1), encoding="utf-8")
        elif sys.argv[1] == "build":
            build(conn, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), Path(sys.argv[3]).resolve())
        else:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
