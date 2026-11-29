-- DB cache / buffer report. Run after the daily pipeline + runner have worked for a while:
--   psql -d tj_finance -X -f scripts/db_cache_report.sql
-- Needs pg_stat_statements (shared_preload_libraries) and pg_buffercache extensions.
-- Reset the collected statements first for a clean window:
--   psql -d tj_finance -X -c "select pg_stat_statements_reset();"

\echo '== 1. Overall hit ratio and temp spill (cumulative) =='
SELECT round(100.0*blks_hit/nullif(blks_hit+blks_read,0),2) AS db_hit_pct,
       temp_files, pg_size_pretty(temp_bytes) AS temp_bytes
FROM pg_stat_database WHERE datname = current_database();

\echo '== 2. Top 15 statements by blocks read from outside shared_buffers =='
SELECT left(regexp_replace(query, '\s+', ' ', 'g'), 110) AS query,
       calls, shared_blks_read AS blks_read,
       round(100.0*shared_blks_hit/nullif(shared_blks_hit+shared_blks_read,0),1) AS hit_pct,
       round(blk_read_time::numeric/1000,1) AS read_s,
       round(total_exec_time::numeric/1000,1) AS total_s
FROM pg_stat_statements
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
ORDER BY shared_blks_read DESC LIMIT 15;

\echo '== 3. Top 10 statements by temp file spill (work_mem too small) =='
SELECT left(regexp_replace(query, '\s+', ' ', 'g'), 110) AS query,
       calls, pg_size_pretty(temp_blks_written*8192) AS temp_written,
       round(total_exec_time::numeric/1000,1) AS total_s
FROM pg_stat_statements
WHERE temp_blks_written > 0
  AND dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
ORDER BY temp_blks_written DESC LIMIT 10;

\echo '== 4. What currently occupies shared_buffers =='
SELECT coalesce(c.relname, '(other)') AS rel, count(*) AS buffers,
       pg_size_pretty(count(*)*8192) AS size, round(avg(b.usagecount),2) AS avg_usage
FROM pg_buffercache b
LEFT JOIN pg_class c ON c.relfilenode = b.relfilenode
  AND b.reldatabase = (SELECT oid FROM pg_database WHERE datname = current_database())
WHERE b.relfilenode IS NOT NULL
GROUP BY 1 ORDER BY 2 DESC LIMIT 12;

\echo '== 5. Buffer fill: used vs total (close to 100% under load means size may be limiting) =='
SELECT count(*) FILTER (WHERE relfilenode IS NOT NULL) AS used,
       count(*) AS total,
       round(100.0*count(*) FILTER (WHERE relfilenode IS NOT NULL)/count(*),1) AS used_pct
FROM pg_buffercache;

\echo '== 6. Average cost of one block read (track_io_timing, ms) =='
SELECT round((sum(blk_read_time)/nullif(sum(shared_blks_read),0))::numeric, 4) AS ms_per_block_read
FROM pg_stat_statements;
