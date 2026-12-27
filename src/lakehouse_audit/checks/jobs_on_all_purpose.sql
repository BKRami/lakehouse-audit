-- Scheduled work running on all-purpose clusters, which cost more per DBU than job compute.
-- The saving is the real list-price gap between the two SKUs, applied to the minutes in which a
-- job was running. It is left empty when no matching jobs SKU price exists.
{priced_usage},
cluster_config AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by
  FROM system.compute.clusters
  WHERE cluster_source IN ('UI', 'API')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cluster_minutes AS (
  SELECT DISTINCT
    workspace_id,
    cluster_id,
    CAST(FLOOR(UNIX_SECONDS(start_time) / 60) AS BIGINT) AS minute_idx
  FROM system.compute.node_timeline
  WHERE start_time >= CAST('{start_date}' AS TIMESTAMP)
    AND start_time < CAST('{end_date}' AS TIMESTAMP)
),
task_compute AS (
  SELECT workspace_id, job_id, period_start_time, period_end_time, EXPLODE(compute_ids) AS cluster_id
  FROM system.lakeflow.job_task_run_timeline
  WHERE period_end_time >= CAST('{start_date}' AS TIMESTAMP)
    AND period_start_time < CAST('{end_date}' AS TIMESTAMP)
),
job_tasks_on_cluster AS (
  SELECT
    t.workspace_id,
    t.cluster_id,
    t.job_id,
    CAST(FLOOR(UNIX_SECONDS(t.period_start_time) / 60) AS BIGINT) AS first_minute,
    CAST(CEIL(UNIX_SECONDS(t.period_end_time) / 60) AS BIGINT) AS last_minute
  FROM task_compute AS t
  JOIN cluster_config AS c ON c.workspace_id = t.workspace_id AND c.cluster_id = t.cluster_id
),
running AS (
  SELECT workspace_id, cluster_id, COUNT(*) AS running_minutes
  FROM cluster_minutes
  GROUP BY 1, 2
),
job_minutes AS (
  SELECT m.workspace_id, m.cluster_id, COUNT(DISTINCT m.minute_idx) AS job_minutes
  FROM cluster_minutes AS m
  JOIN job_tasks_on_cluster AS t
    ON t.workspace_id = m.workspace_id
    AND t.cluster_id = m.cluster_id
    AND m.minute_idx >= t.first_minute
    AND m.minute_idx < t.last_minute
  GROUP BY 1, 2
),
job_counts AS (
  SELECT workspace_id, cluster_id, COUNT(DISTINCT job_id) AS job_count, MIN(job_id) AS example_job_id
  FROM job_tasks_on_cluster
  GROUP BY 1, 2
),
cluster_cost AS (
  SELECT
    u.workspace_id,
    u.cluster_id,
    SUM(u.cost) AS cost,
    SUM(CASE WHEN u.sku_name LIKE '%ALL_PURPOSE_COMPUTE%'
      THEN u.quantity * (u.unit_price
        - CAST(jp.pricing.effective_list.default AS DOUBLE) * {price_factor}) END) AS price_gap
  FROM priced_usage AS u
  LEFT JOIN system.billing.list_prices AS jp
    ON jp.sku_name = REPLACE(u.sku_name, 'ALL_PURPOSE_COMPUTE', 'JOBS_COMPUTE')
    AND jp.cloud = u.cloud
    AND jp.usage_unit = u.usage_unit
    AND jp.currency_code = 'USD'
    AND u.usage_end_time >= jp.price_start_time
    AND (jp.price_end_time IS NULL OR u.usage_end_time < jp.price_end_time)
  WHERE u.cluster_id IS NOT NULL
  GROUP BY 1, 2
)
SELECT
  c.workspace_id,
  'cluster' AS resource_type,
  c.cluster_id AS resource_id,
  c.cluster_name AS resource_name,
  c.owned_by AS owner,
  k.cost AS cost,
  k.price_gap * j.job_minutes / r.running_minutes AS estimated_saving,
  n.job_count,
  n.example_job_id,
  ROUND(j.job_minutes / 60.0, 1) AS job_hours,
  ROUND(100.0 * j.job_minutes / r.running_minutes, 1) AS job_share_pct
FROM job_minutes AS j
JOIN running AS r ON r.workspace_id = j.workspace_id AND r.cluster_id = j.cluster_id
JOIN job_counts AS n ON n.workspace_id = j.workspace_id AND n.cluster_id = j.cluster_id
JOIN cluster_config AS c ON c.workspace_id = j.workspace_id AND c.cluster_id = j.cluster_id
LEFT JOIN cluster_cost AS k ON k.workspace_id = j.workspace_id AND k.cluster_id = j.cluster_id
ORDER BY estimated_saving DESC
