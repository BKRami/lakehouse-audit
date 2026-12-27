-- Money spent on job runs that ended badly, plus how often jobs were retried or repaired.
-- Only the final state counts: a run repaired to success is reported but not priced as waste.
-- Runs on all-purpose clusters show no cost because billing does not attribute them to a run.
{priced_usage},
run_ends AS (
  SELECT workspace_id, job_id, run_id, trigger_type, result_state, period_end_time
  FROM system.lakeflow.job_run_timeline
  WHERE period_end_time >= CAST('{start_date}' AS TIMESTAMP)
    AND period_end_time < CAST('{end_date}' AS TIMESTAMP)
    AND result_state IS NOT NULL
    AND run_type = 'JOB_RUN'
),
runs AS (
  SELECT
    workspace_id,
    job_id,
    run_id,
    MAX_BY(result_state, period_end_time) AS final_state,
    COUNT(*) AS attempts,
    MAX(CASE WHEN trigger_type = 'ONETIME_RETRY' THEN 1 ELSE 0 END) AS is_retry
  FROM run_ends
  GROUP BY 1, 2, 3
),
run_cost AS (
  SELECT workspace_id, job_id, job_run_id, SUM(cost) AS cost
  FROM priced_usage
  WHERE job_run_id IS NOT NULL
  GROUP BY 1, 2, 3
),
job_names AS (
  SELECT workspace_id, job_id, name, run_as_user_name
  FROM system.lakeflow.jobs
  QUALIFY ROW_NUMBER() OVER (PARTITION BY workspace_id, job_id ORDER BY change_time DESC) = 1
),
per_job AS (
  SELECT
    r.workspace_id,
    r.job_id,
    SUM(k.cost) AS cost,
    SUM(CASE WHEN r.final_state IN ('FAILED', 'ERROR', 'TIMED_OUT') THEN k.cost END) AS failed_cost,
    COUNT(*) AS total_runs,
    SUM(CASE WHEN r.final_state IN ('FAILED', 'ERROR', 'TIMED_OUT') THEN 1 ELSE 0 END) AS failed_runs,
    SUM(r.is_retry) AS retry_runs,
    SUM(CASE WHEN r.attempts > 1 THEN 1 ELSE 0 END) AS repaired_runs
  FROM runs AS r
  LEFT JOIN run_cost AS k
    ON k.workspace_id = r.workspace_id AND k.job_id = r.job_id AND k.job_run_id = r.run_id
  GROUP BY 1, 2
)
SELECT
  p.workspace_id,
  'job' AS resource_type,
  p.job_id AS resource_id,
  n.name AS resource_name,
  n.run_as_user_name AS owner,
  p.cost,
  CASE WHEN p.failed_runs = 0 THEN 0 ELSE p.failed_cost END AS estimated_saving,
  p.total_runs,
  p.failed_runs,
  p.retry_runs,
  p.repaired_runs
FROM per_job AS p
LEFT JOIN job_names AS n ON n.workspace_id = p.workspace_id AND n.job_id = p.job_id
WHERE p.failed_runs + p.retry_runs + p.repaired_runs > 0
ORDER BY estimated_saving DESC
