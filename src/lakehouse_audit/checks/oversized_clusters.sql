-- Clusters whose workers stay lightly loaded even while busy.
-- Job clusters get a new ID on every run, so they are grouped by job.
-- Savings come from a projected worker count, never a flat percentage. Idle time is excluded
-- because the idle check already covers it.
{priced_usage},
cluster_config AS (
  SELECT workspace_id, cluster_id, cluster_name, owned_by, worker_node_type
  FROM system.compute.clusters
  QUALIFY ROW_NUMBER() OVER (PARTITION BY workspace_id, cluster_id ORDER BY change_time DESC) = 1
),
cluster_job AS (
  SELECT workspace_id, cluster_id, MAX(job_id) AS job_id
  FROM priced_usage
  WHERE cluster_id IS NOT NULL AND job_id IS NOT NULL
  GROUP BY 1, 2
),
job_names AS (
  SELECT workspace_id, job_id, name
  FROM system.lakeflow.jobs
  QUALIFY ROW_NUMBER() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
units AS (
  SELECT
    c.workspace_id,
    c.cluster_id,
    CASE WHEN j.job_id IS NULL THEN 'cluster' ELSE 'job' END AS resource_type,
    COALESCE(j.job_id, c.cluster_id) AS resource_id,
    CASE WHEN j.job_id IS NULL THEN c.cluster_name ELSE n.name END AS resource_name,
    c.owned_by,
    c.worker_node_type
  FROM cluster_config AS c
  LEFT JOIN cluster_job AS j ON j.workspace_id = c.workspace_id AND j.cluster_id = c.cluster_id
  LEFT JOIN job_names AS n ON n.workspace_id = j.workspace_id AND n.job_id = j.job_id
),
node_minutes AS (
  SELECT
    workspace_id,
    cluster_id,
    instance_id,
    driver,
    CAST(FLOOR(UNIX_SECONDS(start_time) / 60) AS BIGINT) AS minute_idx,
    COALESCE(cpu_user_percent, 0) + COALESCE(cpu_system_percent, 0)
      + COALESCE(cpu_wait_percent, 0) AS cpu,
    COALESCE(mem_used_percent, 0) AS mem
  FROM system.compute.node_timeline
  WHERE start_time >= CAST('{start_date}' AS TIMESTAMP)
    AND start_time < CAST('{end_date}' AS TIMESTAMP)
),
cluster_minutes AS (
  SELECT
    workspace_id,
    cluster_id,
    minute_idx,
    MAX(cpu) AS busiest_cpu,
    COUNT(DISTINCT CASE WHEN NOT driver THEN instance_id END) AS workers
  FROM node_minutes
  GROUP BY 1, 2, 3
),
unit_minutes AS (
  SELECT
    u.workspace_id,
    u.resource_type,
    u.resource_id,
    COUNT(*) AS running_minutes,
    SUM(CASE WHEN m.busiest_cpu >= {idle_cpu_pct} THEN 1 ELSE 0 END) AS active_minutes,
    AVG(CASE WHEN m.busiest_cpu >= {idle_cpu_pct} THEN m.workers END) AS avg_workers
  FROM cluster_minutes AS m
  JOIN units AS u ON u.workspace_id = m.workspace_id AND u.cluster_id = m.cluster_id
  GROUP BY 1, 2, 3
),
worker_load AS (
  SELECT
    u.workspace_id,
    u.resource_type,
    u.resource_id,
    PERCENTILE(n.cpu, 0.95) AS cpu_p95,
    PERCENTILE(n.mem, 0.95) AS mem_p95
  FROM node_minutes AS n
  JOIN cluster_minutes AS m
    ON m.workspace_id = n.workspace_id AND m.cluster_id = n.cluster_id AND m.minute_idx = n.minute_idx
  JOIN units AS u ON u.workspace_id = n.workspace_id AND u.cluster_id = n.cluster_id
  WHERE NOT n.driver AND m.busiest_cpu >= {idle_cpu_pct}
  GROUP BY 1, 2, 3
),
unit_cost AS (
  SELECT u.workspace_id, u.resource_type, u.resource_id, SUM(p.cost) AS cost
  FROM priced_usage AS p
  JOIN units AS u ON u.workspace_id = p.workspace_id AND u.cluster_id = p.cluster_id
  GROUP BY 1, 2, 3
),
unit_labels AS (
  SELECT workspace_id, resource_type, resource_id, MAX(resource_name) AS resource_name,
    MAX(owned_by) AS owned_by, MAX(worker_node_type) AS worker_node_type
  FROM units
  GROUP BY 1, 2, 3
),
sized AS (
  SELECT
    l.workspace_id, l.resource_type, l.resource_id, l.resource_name, l.owned_by, l.worker_node_type,
    k.cost, m.running_minutes, m.active_minutes, m.avg_workers, w.cpu_p95, w.mem_p95,
    GREATEST(1, CEIL(m.avg_workers * GREATEST(w.cpu_p95, w.mem_p95) / {target_util_pct}))
      AS suggested_workers
  FROM unit_labels AS l
  JOIN unit_minutes AS m ON m.workspace_id = l.workspace_id
    AND m.resource_type = l.resource_type AND m.resource_id = l.resource_id
  JOIN worker_load AS w ON w.workspace_id = l.workspace_id
    AND w.resource_type = l.resource_type AND w.resource_id = l.resource_id
  LEFT JOIN unit_cost AS k ON k.workspace_id = l.workspace_id
    AND k.resource_type = l.resource_type AND k.resource_id = l.resource_id
)
SELECT
  workspace_id,
  resource_type,
  resource_id,
  resource_name,
  owned_by AS owner,
  cost,
  cost * active_minutes / running_minutes
    * (1 - (suggested_workers + 1) / (avg_workers + 1)) AS estimated_saving,
  ROUND(cpu_p95, 1) AS cpu_p95_pct,
  ROUND(mem_p95, 1) AS mem_p95_pct,
  ROUND(avg_workers, 1) AS avg_workers,
  suggested_workers,
  worker_node_type
FROM sized
WHERE cpu_p95 < {oversized_pct}
  AND mem_p95 < {oversized_pct}
  AND active_minutes >= {min_active_minutes}
  AND suggested_workers < avg_workers
ORDER BY estimated_saving DESC
