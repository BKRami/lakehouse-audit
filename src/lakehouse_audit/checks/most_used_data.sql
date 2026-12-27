--1. Find the tables people really use. Usually it's a small share of the 200:
SELECT source_table_full_name,
       count(*) AS reads,
       count(DISTINCT created_by) AS users
FROM system.access.table_lineage
WHERE event_date >= current_date() - INTERVAL 90 DAYS
  AND source_table_full_name IS NOT NULL
GROUP BY ALL
ORDER BY reads DESC;


--shows which tools and users generate the load
SELECT client_application, executed_by, compute.warehouse_id,
       count(*) AS queries,
       round(sum(total_duration_ms)/3600000, 1) AS query_hours
FROM system.query.history
WHERE start_time >= current_date() - INTERVAL 30 DAYS
GROUP BY ALL
ORDER BY query_hours DESC;