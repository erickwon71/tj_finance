"""Machine comparison of one filing's '사업의 내용' tables: DART source XML vs DB biz_section_tables.

Design: docs/plans/verification_note_biz_expansion_design_2026-10-27.md (scope 'biz').

Independent of the production reader (fin2/extract/biz_section.py reads with an XML parser and
its own span expansion): this module parses the source with lxml's HTML parser and expands
rowspan/colspan itself, so a reader bug cannot make both sides agree. Layer 2 stores the PRINTED
grid (R0-2), so the check is a text comparison of grids; whitespace and the `&cr;` line-break
marker are ignored on both sides, nothing else.

Per stored table (a biz_section_tables row):
- the source table with the best cell overlap (>= MATCH_MIN) is its counterpart;
- equal grids -> clean; otherwise `cell` findings (same shape) or `row_missing` / `row_extra`
  (shape differs, rows aligned with difflib);
- no counterpart -> `extra_table`.
Source numeric tables inside the '사업의 내용' section that no stored table matches are NOT
findings: layer 2 stores a selected subset by design (find_biz_subsections / catalog rules) and
which source tables count as targets is a user decision still open (design doc 6-1). They are
only counted (`unstored_numeric_tables`).
Findings err toward "mismatch": a false mismatch costs review time, a false clean hides a defect.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field

from lxml import etree

from fin2.verification import machine_compare as mc

# mb1 (2026-10-27): first version.
# mb2 (2026-10-27): empty cells are ignored when grids are compared. Layer 2 keeps a leading ''
# cell on single-cell unit tables ("(단위 : 백만원)") that the source does not have (138 row pairs in
# the first 280 mismatching filings); that is a layout trace, not a printed value (R0-2). A table
# that differs only in where its empty cells sit is counted (`empty_shape`), never a finding.
# mb3 (2026-10-28): a table's rows are its own <tr> elements only; a <tr> of a table nested in one
# of its cells belongs to that inner table (machine_compare._grid flattened them, so a cell holding
# a nested table made the source table look bigger than the stored one: false extra_table /
# row_extra on 20220516000936 and likely 20160408002193).
# mb4 (2026-10-28): the counterpart of a stored table is the source table with an IDENTICAL grid
# when there is one, otherwise the best cell overlap with ties broken by row order. A correction
# report ([정정전] / [정정후]) holds both versions of a table with the same cells in a different
# order; matching by cell set alone paired the stored 정정후 table with the 정정전 one (20160408002193).
# mb5 (2026-10-28): (1) angle-bracket body text ("<Clinical Pharmacology in Drug Development>",
# "<MIRAE>") is kept as text: the HTML parser drops an unknown <name ...> together with its words,
# so the source cell came out shorter than the printed one. A "<name" is a real tag only if the
# name is one of the DART tag names collected from 494 filings (REAL_TAGS) and it carries no
# attribute or attributes with "=". This is written here, not imported from the production
# reader, so the two stay independent. (2) rows with no text at all are not rows of the grid.
# mb6 (2026-12-11): "<" + digit ("<2021년도>", "<2015.12.31>", table captions such as the one above
# a 단위 cell) is body text as well - no DART tag name starts with a digit - but _TAGLIKE only matched
# names starting with a letter, so the HTML parser dropped the whole "<2021년도" and the source row
# read "(단위:천원)" alone: false row_extra + row_missing on 8 filings of 비씨엔씨·에스제이엠홀딩스.
# Also an unclosed "<" (printed inequality "0.5<IB(111)/IH2(200)≤1.5") is text: 와이지-원 4 filings.
TOOL_VERSION = "mb6"

MATCH_MIN = 0.5            # minimum cell-set Jaccard for a source table to count as counterpart
MAX_FINDINGS = 400         # per filing; more than this is a parser problem, not a list to page

_WS = re.compile(r"\s+")
_NUM = re.compile(r"\d")


def norm(s) -> str:
    """Comparison form of a cell: no whitespace, no `&cr;`."""
    return _WS.sub("", str(s if s is not None else "").replace("&cr;", ""))


@dataclass
class SrcGrid:
    idx: int                       # document order of the <table>
    cells: list                    # rows of normalized text, spans expanded
    in_section: bool = False       # inside a '사업의 내용' section
    cellset: frozenset = field(default_factory=frozenset)

    @property
    def numeric(self) -> bool:
        return any(_NUM.search(c) for r in self.cells for c in r)


_CELL_TAGS = ("td", "th", "te", "tu")

# Tag names of DART document XML seen closed with </NAME> in 494 sampled filings (2026-10-28).
REAL_TAGS = frozenset("""TD TR TE P COL TH SPAN COLGROUP TBODY TABLE TU THEAD PGBRK TITLE TABLE-GROUP
SECTION-1 SECTION-2 SECTION-3 LIBRARY COMMENT LIBRARYLIST INSERTION FILENAME IMG IMG-CAPTION IMAGE A
EXTRACTION BODY DOCUMENT DOCUMENT-NAME FORMULA-VERSION COMPANY-NAME COVER-TITLE COVER WARNING SUMMARY
APPENDIX DOCUMENT-HEADER TOC TFOOT""".split())
_TAGLIKE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9-]*)([^<>]*)>")


_DIGIT_ANGLE = re.compile(r"<(?=\d[^<>]*>)")
# mb6: a "<" that is not closed by ">" before the next "<" (a printed inequality such as
# "0.5<IB(111)/IH2(200)≤1.5</P>") is text, never a tag.
_UNCLOSED_LT = re.compile(r"<(?![^<>]*>)")


def _escape_body_angle_text(txt: str) -> str:
    def fix(m):
        slash, name, attrs = m.group(1), m.group(2).upper(), m.group(3)
        a = attrs.strip()
        real = name in REAL_TAGS and (bool(slash) or a in ("", "/") or "=" in a)
        return m.group(0) if real else "&lt;" + m.group(0)[1:]
    return _UNCLOSED_LT.sub("&lt;", _DIGIT_ANGLE.sub("&lt;", _TAGLIKE.sub(fix, txt)))


def _own_grid(table, clean=None, copies: bool = True) -> list:
    """Grid of one <table>, rowspan/colspan expanded, its own rows only. Cells are `norm`ed
    (comparison form) unless `clean` is given (machine_note keeps the printed text). `copies=False` leaves the cells a rowspan /
    colspan covers EMPTY instead of repeating the value (one merged amount is one amount)."""
    clean = clean or norm
    trs = []
    for tr in table.iter("tr"):
        a = tr.getparent()
        while a is not None and not (isinstance(a.tag, str) and a.tag.lower() == "table"):
            a = a.getparent()
        if a is table:
            trs.append(tr)
    occupied: dict = {}
    out = []
    for r, tr in enumerate(trs):
        row: dict = {}
        col = 0
        for c in tr:
            if not (isinstance(c.tag, str) and c.tag.lower() in _CELL_TAGS):
                continue
            while (r, col) in occupied:
                row[col] = occupied[(r, col)]
                col += 1
            try:
                cs = max(1, int(c.get("colspan") or 1))
                rs = max(1, int(c.get("rowspan") or 1))
            except ValueError:
                cs = rs = 1
            txt = clean(mc._text(c))
            for dc in range(cs):
                row[col + dc] = txt if (copies or dc == 0) else ""
                for dr in range(1, rs):
                    occupied[(r + dr, col + dc)] = txt if copies else ""
            col += cs
        while (r, col) in occupied:
            row[col] = occupied[(r, col)]
            col += 1
        if row:
            out.append([row[k] for k in sorted(row)])
    return out


def parse_source_root(path: str, prepare=None):
    """lxml HTML tree of a DART XML file (HTML parser, independent of the production reader).
    `prepare` (bytes -> bytes) is applied to the file content before decoding."""
    raw = open(path, "rb").read()          # the caller resolves the SD mirror (no NAS stat here)
    if prepare is not None:
        raw = prepare(raw)
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("cp949", "replace")
    txt = re.sub(r"<\?xml[^>]*\?>", "", txt, count=1)
    txt = _escape_body_angle_text(txt)
    return etree.fromstring(txt.encode("utf-8"), etree.HTMLParser(recover=True, encoding="utf-8"))


def load_source_grids(path: str) -> tuple[list[SrcGrid], bool]:
    """All tables of the document as normalized grids + whether a '사업의 내용' section exists."""
    root = parse_source_root(path)
    els = list(root.iter("table"))           # keeps the element proxies alive: id() stays stable
    grids: list[SrcGrid] = []
    by_el: dict[int, SrcGrid] = {}
    for i, tb in enumerate(els):
        rows = _own_grid(tb)
        if not rows:
            continue
        g = SrcGrid(idx=i, cells=rows, cellset=frozenset(c for r in rows for c in r if c))
        grids.append(g)
        by_el[id(tb)] = g
    found = False
    for sec in root.iter():
        if not (isinstance(sec.tag, str) and sec.tag.lower().startswith("section")):
            continue
        t = sec.find("title")
        title = norm(mc._text(t)) if t is not None else ""
        if "사업의내용" not in title or "주석" in title:
            continue
        found = True
        for tb in sec.iter("table"):
            g = by_el.get(id(tb))
            if g is not None:
                g.in_section = True
    return grids, found


@dataclass
class Result:
    verdict: str = "clean"          # clean / mismatch / no_source / no_structure / error
    findings: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def _jaccard(a: frozenset, b: frozenset) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _row_label(row: list) -> str:
    return next((c for c in row if c), "")[:120]


def _key(grid: list) -> tuple:
    """Hashable form of a grid with empty cells dropped (the comparison form)."""
    return tuple(t for t in (tuple(c for c in row if c) for row in grid) if t)


def _drop_empty(grid: list) -> list:
    return [r for r in ([c for c in row if c] for row in grid) if r]


def _diff_grids(db: list, src: list) -> list[dict]:
    """Cell / row level differences of two normalized grids (db vs source), empty cells ignored
    (so `col` counts non-empty cells of the row)."""
    db, src = _drop_empty(db), _drop_empty(src)
    out: list[dict] = []
    if len(db) == len(src) and all(len(a) == len(b) for a, b in zip(db, src)):
        for r, (a, b) in enumerate(zip(db, src)):
            for c, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    out.append({"kind": "cell", "row": r, "col": c, "label": _row_label(src[r]),
                                "header": src[0][c] if src and c < len(src[0]) else "",
                                "db": x, "src": y})
        return out
    dbt = [tuple(r) for r in db]
    srt = [tuple(r) for r in src]
    sm = difflib.SequenceMatcher(None, dbt, srt, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        if op == "replace" and (i2 - i1) == (j2 - j1):
            for k in range(i2 - i1):
                a, b = db[i1 + k], src[j1 + k]
                if len(a) == len(b):
                    for c, (x, y) in enumerate(zip(a, b)):
                        if x != y:
                            out.append({"kind": "cell", "row": j1 + k, "col": c,
                                        "label": _row_label(b), "header": "", "db": x, "src": y})
                else:
                    out.append({"kind": "row_missing", "row": j1 + k, "label": _row_label(b),
                                "src": list(b)})
                    out.append({"kind": "row_extra", "row": i1 + k, "label": _row_label(a),
                                "db": list(a)})
            continue
        for k in range(j1, j2):
            if op in ("replace", "insert"):
                out.append({"kind": "row_missing", "row": k, "label": _row_label(src[k]),
                            "src": list(src[k])})
        for k in range(i1, i2):
            if op in ("replace", "delete"):
                out.append({"kind": "row_extra", "row": k, "label": _row_label(db[k]),
                            "db": list(db[k])})
    return out


def compare(db_tables: list[dict], grids: list[SrcGrid],
            section_found: bool, max_findings: int | None = MAX_FINDINGS) -> Result:
    """db_tables: [{table_ord, domain, metric, grid}] of one filing."""
    res = Result()
    used: set[int] = set()
    exact_index: dict = {}
    for g in grids:
        exact_index.setdefault(_key(g.cells), g)
    counts = {"db_tables": len(db_tables), "exact": 0, "differs": 0, "extra_table": 0}
    for t in db_tables:
        dbg = [[norm(c) for c in row] for row in (t["grid"] or [])]
        dbset = frozenset(c for r in dbg for c in r if c)
        best, bi = 0.0, exact_index.get(_key(dbg))
        if bi is not None:
            best = 1.0
        else:
            scored = sorted(((_jaccard(dbset, g.cellset), g) for g in grids),
                            key=lambda x: -x[0])
            if scored and scored[0][0] > 0:
                top = [x for x in scored[:8] if x[0] >= scored[0][0] - 0.05]
                flat = [c for r in dbg for c in r if c]
                best, bi = max(top, key=lambda x: (x[0], difflib.SequenceMatcher(
                    None, flat, [c for r in x[1].cells for c in r if c], autojunk=False).ratio()))
        if bi is None or best < MATCH_MIN:
            counts["extra_table"] += 1
            res.findings.append({"kind": "extra_table", "table_ord": t["table_ord"],
                                 "domain": t["domain"], "metric": t["metric"], "match": round(best, 2),
                                 "head": [c for r in dbg[:2] for c in r][:8]})
            continue
        used.add(bi.idx)
        if dbg == bi.cells:
            counts["exact"] += 1
            continue
        if _drop_empty(dbg) == _drop_empty(bi.cells):
            counts["exact"] += 1
            counts["empty_shape"] = counts.get("empty_shape", 0) + 1
            continue
        counts["differs"] += 1
        for d in _diff_grids(dbg, bi.cells):
            res.findings.append({**d, "table_ord": t["table_ord"], "domain": t["domain"],
                                 "metric": t["metric"], "match": round(best, 2),
                                 "src_table": bi.idx})
    counts["unstored_numeric_tables"] = sum(1 for g in grids
                                            if g.in_section and g.numeric and g.idx not in used)
    counts["section_numeric_tables"] = sum(1 for g in grids if g.in_section and g.numeric)
    res.counts = counts
    if not section_found and not db_tables:
        res.verdict = "no_structure"
    elif res.findings:
        res.verdict = "mismatch"
    else:
        res.verdict = "clean"
    if max_findings is not None and len(res.findings) > max_findings:
        counts["findings_total"] = len(res.findings)
        res.findings = res.findings[:max_findings]
    return res


def compare_filing(conn, rcept: str, xml_path: str,
                   max_findings: int | None = MAX_FINDINGS) -> Result:
    """Compare one filing against its source file (conn: SQLAlchemy connection)."""
    from sqlalchemy import text
    rows = conn.execute(text(
        "SELECT table_ord, domain, metric, grid FROM biz_section_tables "
        "WHERE rcept_no = :r ORDER BY table_ord"), {"r": rcept}).mappings().all()
    grids, found = load_source_grids(xml_path)
    return compare([dict(r) for r in rows], grids, found, max_findings)


def to_json(res: Result) -> tuple[str, str]:
    return (json.dumps(res.counts, ensure_ascii=False),
            json.dumps(res.findings, ensure_ascii=False, default=str))
