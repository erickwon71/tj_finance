"""Size share of the loaded *items* in note_lines and the biz_* tables.

What an "item" is:
  - note_lines          : the note title taken from report_tables.section_path
                          ('19. 종업원 급여 :19.1 확정급여제도' -> '종업원급여').
                          Tables without a note title ('5. 재무제표 주석') are grouped as
                          '(제목 없는 주석 본문)'; rows with no report_tables match as '(report_tables 미연결)'.
  - biz_metrics(_periodic): the `metric` column.
  - biz_section_tables  : the `metric` column (grid jsonb + narrative are the TOAST part).

Size model (approximation, stated on purpose): per-item share = item's summed row bytes
(pg_column_size of the row + 28 B tuple header/pointer; for biz_section_tables the stored size
of grid/narrative instead) divided by the table total. est_total_bytes = that share x the real
pg_total_relation_size (heap + TOAST + indexes), so every table's items add up to its real size.

Results are written to public.db_size_by_item (rebuilt for the scanned tables on every run) so they
can be sorted any way in psql:
    SELECT * FROM db_size_by_item WHERE source_table = 'note_lines' ORDER BY est_total_bytes DESC;

Usage:
    .venv/bin/python scripts/db_size_by_item.py                 # everything (note_lines takes a while)
    .venv/bin/python scripts/db_size_by_item.py --only biz      # biz_* tables only (fast)
    .venv/bin/python scripts/db_size_by_item.py --only note --limit-corps 40   # timing test
"""
import argparse
import time
from collections import defaultdict

import psycopg2

# Same normalisation the preview used: keep the text before the first ':', drop the leading note number,
# remove all whitespace. Generic container headings carry no note title.
ITEM_SQL = """
    CASE
      WHEN t.rcept_no IS NULL THEN '(report_tables 미연결)'
      WHEN norm.item IN ('', '재무제표주석', '연결재무제표주석', '별도재무제표주석', '주석')
        THEN '(제목 없는 주석 본문)'
      ELSE norm.item
    END
"""
NORM_LATERAL = """
    LEFT JOIN LATERAL (
      SELECT regexp_replace(
               regexp_replace(split_part(t.section_path, ':', 1),
                              '^\\s*[0-9]+(\\.[0-9]+)*\\s*[\\.\\)]?\\s*', ''),
               '\\s+', '', 'g') AS item
    ) norm ON true
"""
TUPLE_OVERHEAD = 28  # 24 B heap tuple header + 4 B line pointer

DDL = """
CREATE TABLE IF NOT EXISTS public.db_size_by_item (
    source_table    text        NOT NULL,
    item            text        NOT NULL,
    row_count       bigint      NOT NULL,
    row_bytes       bigint      NOT NULL,
    est_total_bytes bigint      NOT NULL,
    share_pct       numeric(7,4) NOT NULL,
    refreshed_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_table, item)
)
"""


def total_size(cur, table):
    cur.execute("SELECT pg_total_relation_size(%s::regclass)", (f"public.{table}",))
    return cur.fetchone()[0]


def scan_note_lines(conn, chunk_size, limit_corps):
    cur = conn.cursor()
    cur.execute("SELECT corp_code FROM public.corporations ORDER BY 1")
    corps = [r[0] for r in cur.fetchall()]
    if limit_corps:
        corps = corps[:limit_corps]
    agg = defaultdict(lambda: [0, 0])
    started = time.time()
    for i in range(0, len(corps), chunk_size):
        chunk = corps[i:i + chunk_size]
        cur.execute(f"""
            SELECT {ITEM_SQL} AS item, count(*), sum(pg_column_size(n.*)) + count(*) * {TUPLE_OVERHEAD}
            FROM public.note_lines n
            LEFT JOIN public.report_tables t
              ON t.rcept_no = n.rcept_no AND t.statement = n.statement
             AND t.basis = n.basis AND t.table_seq = n.table_seq
            {NORM_LATERAL}
            WHERE n.corp_code = ANY(%s)
            GROUP BY 1
        """, (chunk,))
        for item, n, b in cur.fetchall():
            agg[item][0] += n
            agg[item][1] += int(b)
        conn.rollback()  # end the read transaction between chunks
        done = min(i + chunk_size, len(corps))
        print(f"  note_lines {done}/{len(corps)} corps  {time.time() - started:,.0f}s", flush=True)
    return agg


def scan_group_by(conn, table, column, bytes_expr, row_count_extra=""):
    cur = conn.cursor()
    cur.execute(f"""
        SELECT coalesce({column}, '(NULL)'), count(*), sum({bytes_expr}) {row_count_extra}
        FROM public.{table} b GROUP BY 1
    """)
    agg = {r[0]: [r[1], int(r[2])] for r in cur.fetchall()}
    conn.rollback()
    return agg


def store(conn, source_table, agg):
    cur = conn.cursor()
    total_rows_bytes = sum(v[1] for v in agg.values()) or 1
    real_total = total_size(cur, source_table)
    cur.execute("DELETE FROM public.db_size_by_item WHERE source_table = %s", (source_table,))
    for item, (n, b) in agg.items():
        share = b / total_rows_bytes
        cur.execute("""INSERT INTO public.db_size_by_item
                       (source_table, item, row_count, row_bytes, est_total_bytes, share_pct)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (source_table, item, n, b, round(real_total * share), round(share * 100, 4)))
    conn.commit()


def show(conn, source_table, top):
    cur = conn.cursor()
    cur.execute("""SELECT item, row_count, est_total_bytes, share_pct
                   FROM public.db_size_by_item WHERE source_table = %s
                   ORDER BY est_total_bytes DESC""", (source_table,))
    rows = cur.fetchall()
    total = sum(r[2] for r in rows)
    print(f"\n== {source_table}: {len(rows):,} items, {total / 1e9:,.2f} GB (heap+TOAST+index) ==")
    print(f"{'#':>3}  {'item':<34} {'rows':>13} {'est size':>10} {'share':>7} {'cum':>7}")
    cum = 0.0
    for rank, (item, n, size, share) in enumerate(rows[:top], 1):
        cum += float(share)
        print(f"{rank:>3}  {item[:34]:<34} {n:>13,} {size / 1e6:>8,.0f}MB {float(share):>6.2f}% {cum:>6.1f}%")
    rest = rows[top:]
    if rest:
        rest_share = sum(float(r[3]) for r in rest)
        print(f"     (나머지 {len(rest):,}개 항목)".ljust(40)
              + f"{sum(r[1] for r in rest):>13,} {sum(r[2] for r in rest) / 1e6:>8,.0f}MB {rest_share:>6.2f}%")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["note", "biz"], help="scan only note_lines or only the biz_* tables")
    ap.add_argument("--chunk-size", type=int, default=60, help="corps per note_lines query")
    ap.add_argument("--limit-corps", type=int, default=0, help="timing test: only the first N corps")
    ap.add_argument("--top", type=int, default=30)
    args = ap.parse_args()

    conn = psycopg2.connect(dbname="tj_finance")
    conn.cursor().execute(DDL)
    conn.commit()
    shown = []
    if args.only in (None, "biz"):
        store(conn, "biz_metrics", scan_group_by(conn, "biz_metrics", "metric", f"pg_column_size(b.*) + {TUPLE_OVERHEAD}"))
        store(conn, "biz_metrics_periodic",
              scan_group_by(conn, "biz_metrics_periodic", "metric", f"pg_column_size(b.*) + {TUPLE_OVERHEAD}"))
        # grid/narrative live in TOAST; count their stored size plus a fixed ~80 B for the inline columns
        store(conn, "biz_section_tables",
              scan_group_by(conn, "biz_section_tables", "metric",
                            f"coalesce(pg_column_size(b.grid), 0) + coalesce(pg_column_size(b.narrative), 0) + 80 + {TUPLE_OVERHEAD}"))
        shown += ["biz_metrics", "biz_metrics_periodic", "biz_section_tables"]
    if args.only in (None, "note"):
        if args.limit_corps:
            print("[test] --limit-corps given: the note_lines table below is NOT the full picture")
        store(conn, "note_lines", scan_note_lines(conn, args.chunk_size, args.limit_corps))
        shown.append("note_lines")
    for t in shown:
        show(conn, t, args.top)
    conn.close()


if __name__ == "__main__":
    main()
