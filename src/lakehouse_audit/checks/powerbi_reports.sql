-- What each Power BI report costs in Databricks.
-- The report ID is only stamped on DirectQuery traffic over the ADBC driver. Everything else falls
-- back to the Power BI workspace, then to the user, so unidentified cost stays visible.
{priced_usage},
{query_cost}
SELECT
  workspace_id,
  CASE
    WHEN powerbi_report_id IS NOT NULL THEN 'powerbi_report'
    WHEN powerbi_workspace_id IS NOT NULL THEN 'powerbi_workspace'
    ELSE 'powerbi_unidentified'
  END AS resource_type,
  COALESCE(powerbi_report_id, powerbi_workspace_id, executed_by, 'unknown') AS resource_id,
  CAST(NULL AS STRING) AS resource_name,
  CAST(NULL AS STRING) AS owner,
  SUM(cost) AS cost,
  CAST(NULL AS DOUBLE) AS estimated_saving,
  COUNT(*) AS queries,
  COUNT(DISTINCT executed_by) AS users,
  ROUND(AVG(duration_ms) / 1000.0, 1) AS avg_seconds
FROM query_cost
WHERE is_powerbi
GROUP BY 1, 2, 3
ORDER BY cost DESC
