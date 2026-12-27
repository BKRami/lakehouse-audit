-- The same tables combined again and again: candidates for one shared gold table.
-- Table names come from lineage, so this shows which tables are combined, not the join keys.
{priced_usage},
{query_cost},
query_tables AS (
  SELECT
    workspace_id,
    statement_id,
    ARRAY_JOIN(SORT_ARRAY(COLLECT_SET(source_table_full_name)), ' + ') AS tables,
    COUNT(DISTINCT source_table_full_name) AS table_count
  FROM system.access.table_lineage
  WHERE event_date >= CAST('{start_date}' AS DATE)
    AND event_date < CAST('{end_date}' AS DATE)
    AND statement_id IS NOT NULL
    AND source_table_full_name IS NOT NULL
    AND source_table_catalog <> 'system'
    AND target_table_full_name IS NULL
    AND COALESCE(direct_access, TRUE)
  GROUP BY 1, 2
)
SELECT
  CAST(NULL AS STRING) AS workspace_id,
  'table_combination' AS resource_type,
  SUBSTRING(MD5(t.tables), 1, 10) AS resource_id,
  t.tables AS resource_name,
  CAST(NULL AS STRING) AS owner,
  SUM(q.cost) AS cost,
  CAST(NULL AS DOUBLE) AS estimated_saving,
  COUNT(*) AS queries,
  COUNT(DISTINCT q.executed_by) AS users,
  COUNT(DISTINCT q.powerbi_report_id) AS powerbi_reports
FROM query_tables AS t
JOIN query_cost AS q ON q.workspace_id = t.workspace_id AND q.statement_id = t.statement_id
WHERE t.table_count >= 2
GROUP BY t.tables
HAVING COUNT(*) >= {min_repeats}
ORDER BY cost DESC
