-- Spend nobody can be held accountable for. This is a visibility gap, not a saving.
{priced_usage}
SELECT
  workspace_id,
  CASE
    WHEN job_id IS NOT NULL THEN 'job'
    WHEN cluster_id IS NOT NULL THEN 'cluster'
    WHEN warehouse_id IS NOT NULL THEN 'warehouse'
    ELSE 'other'
  END AS resource_type,
  COALESCE(job_id, cluster_id, warehouse_id, billing_origin_product) AS resource_id,
  CAST(NULL AS STRING) AS resource_name,
  CAST(NULL AS STRING) AS owner,
  SUM(cost) AS cost,
  CAST(NULL AS DOUBLE) AS estimated_saving,
  billing_origin_product AS product
FROM priced_usage
WHERE {tag_gap}
GROUP BY 1, 2, 3, billing_origin_product
HAVING SUM(quantity) <> 0
ORDER BY cost DESC
