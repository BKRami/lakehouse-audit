-- The tables people really use: where a newcomer should look first.
-- Views are counted as themselves; the tables hidden behind them are not counted again.
{priced_usage},
{query_cost},
reads AS (
  SELECT DISTINCT workspace_id, source_table_full_name, event_id, statement_id, created_by, event_date
  FROM system.access.table_lineage
  WHERE event_date >= CAST('{start_date}' AS DATE)
    AND event_date < CAST('{end_date}' AS DATE)
    AND source_table_full_name IS NOT NULL
    AND source_table_catalog <> 'system'
    AND COALESCE(direct_access, TRUE)
),
table_queries AS (
  SELECT DISTINCT workspace_id, source_table_full_name, statement_id
  FROM reads
  WHERE statement_id IS NOT NULL
),
table_cost AS (
  SELECT
    t.source_table_full_name,
    SUM(q.cost) AS cost,
    COUNT(DISTINCT q.powerbi_report_id) AS powerbi_reports
  FROM table_queries AS t
  JOIN query_cost AS q ON q.workspace_id = t.workspace_id AND q.statement_id = t.statement_id
  GROUP BY 1
),
table_reads AS (
  SELECT
    source_table_full_name,
    COUNT(DISTINCT event_id) AS reads,
    COUNT(DISTINCT created_by) AS users,
    MAX(event_date) AS last_read
  FROM reads
  GROUP BY 1
)
SELECT
  CAST(NULL AS STRING) AS workspace_id,
  'table' AS resource_type,
  r.source_table_full_name AS resource_id,
  CAST(NULL AS STRING) AS resource_name,
  CAST(NULL AS STRING) AS owner,
  c.cost AS cost,
  CAST(NULL AS DOUBLE) AS estimated_saving,
  r.reads,
  r.users,
  COALESCE(c.powerbi_reports, 0) AS powerbi_reports,
  r.last_read
FROM table_reads AS r
LEFT JOIN table_cost AS c ON c.source_table_full_name = r.source_table_full_name
ORDER BY r.reads DESC, r.source_table_full_name
