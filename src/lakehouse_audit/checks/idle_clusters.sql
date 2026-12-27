-- All-purpose clusters left running with nothing to do.
-- A minute is idle when the busiest node is under the CPU threshold (I/O wait counts as work).
-- Only idle time beyond the grace period is counted: that is what auto-termination would remove.
{priced_usage},
cluster_config AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, auto_termination_minutes
  FROM system.compute.clusters
  WHERE cluster_source IN ('UI', 'API')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cluster_minutes AS (
  SELECT
    workspace_id,
    cluster_id,
    CAST(FLOOR(UNIX_SECONDS(start_time) / 60) AS BIGINT) AS minute_idx,
    MAX(COALESCE(cpu_user_percent, 0) + COALESCE(cpu_system_percent, 0)
      + COALESCE(cpu_wait_percent, 0)) AS busiest_cpu
  FROM system.compute.node_timeline
  WHERE start_time >= CAST('{start_date}' AS TIMESTAMP)
    AND start_time < CAST('{end_date}' AS TIMESTAMP)
  GROUP BY 1, 2, 3
),
idle_marked AS (
  SELECT
    workspace_id,
    cluster_id,
    minute_idx - ROW_NUMBER() OVER (
      PARTITION BY workspace_id, cluster_id ORDER BY minute_idx) AS stretch_id
  FROM cluster_minutes
  WHERE busiest_cpu < {idle_cpu_pct}
),
idle_stretches AS (
  SELECT workspace_id, cluster_id, stretch_id, COUNT(*) AS minutes
  FROM idle_marked
  GROUP BY 1, 2, 3
),
idle_totals AS (
  SELECT
    workspace_id,
    cluster_id,
    SUM(minutes) AS idle_minutes,
    MAX(minutes) AS longest_idle_minutes,
    SUM(GREATEST(minutes - {idle_grace_minutes}, 0)) AS avoidable_minutes
  FROM idle_stretches
  GROUP BY 1, 2
),
observed AS (
  SELECT workspace_id, cluster_id, COUNT(*) AS running_minutes
  FROM cluster_minutes
  GROUP BY 1, 2
),
cluster_cost AS (
  SELECT workspace_id, cluster_id, SUM(cost) AS cost
  FROM priced_usage
  WHERE cluster_id IS NOT NULL
  GROUP BY 1, 2
)
SELECT
  c.workspace_id,
  'cluster' AS resource_type,
  c.cluster_id AS resource_id,
  c.cluster_name AS resource_name,
  c.owned_by AS owner,
  k.cost AS cost,
  k.cost * i.avoidable_minutes / o.running_minutes AS estimated_saving,
  ROUND(o.running_minutes / 60.0, 1) AS running_hours,
  ROUND(i.idle_minutes / 60.0, 1) AS idle_hours,
  ROUND(i.longest_idle_minutes / 60.0, 1) AS longest_idle_hours,
  c.auto_termination_minutes AS auto_termination_minutes
FROM cluster_config AS c
JOIN observed AS o ON o.workspace_id = c.workspace_id AND o.cluster_id = c.cluster_id
JOIN idle_totals AS i ON i.workspace_id = c.workspace_id AND i.cluster_id = c.cluster_id
LEFT JOIN cluster_cost AS k ON k.workspace_id = c.workspace_id AND k.cluster_id = c.cluster_id
WHERE i.avoidable_minutes > 0
ORDER BY estimated_saving DESC
