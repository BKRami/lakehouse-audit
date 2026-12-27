-- Which tools and users generate the query load, and on which warehouse.
{priced_usage},
{query_cost}
SELECT
  workspace_id,
  CASE WHEN warehouse_id IS NULL THEN 'other_compute' ELSE 'warehouse' END AS resource_type,
  COALESCE(warehouse_id, 'not a SQL warehouse') AS resource_id,
  tool AS resource_name,
  executed_by AS owner,
  SUM(cost) AS cost,
  CAST(NULL AS DOUBLE) AS estimated_saving,
  COUNT(*) AS queries,
  ROUND(SUM(duration_ms) / 3600000.0, 1) AS query_hours
FROM query_cost
GROUP BY 1, 2, 3, 4, 5
ORDER BY query_hours DESC, queries DESC
