-- Shared CTEs, placed after priced_usage. Billing charges a warehouse, not a query, so each
-- warehouse's daily cost is split across that day's queries by the compute work each one used.
-- Idle warehouse time is therefore spread over the queries. Query text is never read.
query_runs AS (
  SELECT
    q.workspace_id,
    q.statement_id,
    q.compute.warehouse_id AS warehouse_id,
    CAST(q.start_time AS DATE) AS run_date,
    COALESCE(q.client_application, 'Unknown') AS tool,
    LOWER(q.client_application) LIKE '%power%bi%'
      OR q.query_tags['@@powerbi_activity_id'] IS NOT NULL AS is_powerbi,
    q.query_tags['@@powerbi_report_id'] AS powerbi_report_id,
    q.query_tags['@@powerbi_workspace_id'] AS powerbi_workspace_id,
    q.executed_by,
    COALESCE(q.total_task_duration_ms, 0) AS work_ms,
    COALESCE(q.total_duration_ms, 0) AS duration_ms
  FROM system.query.history AS q
  WHERE q.start_time >= CAST('{start_date}' AS TIMESTAMP)
    AND q.start_time < CAST('{end_date}' AS TIMESTAMP)
),
warehouse_day_cost AS (
  SELECT workspace_id, warehouse_id, usage_date, SUM(cost) AS cost
  FROM priced_usage
  WHERE warehouse_id IS NOT NULL
  GROUP BY 1, 2, 3
),
warehouse_day_work AS (
  SELECT workspace_id, warehouse_id, run_date, SUM(work_ms) AS work_ms
  FROM query_runs
  WHERE warehouse_id IS NOT NULL
  GROUP BY 1, 2, 3
),
query_cost AS (
  SELECT q.*, c.cost * q.work_ms / NULLIF(w.work_ms, 0) AS cost
  FROM query_runs AS q
  LEFT JOIN warehouse_day_work AS w
    ON w.workspace_id = q.workspace_id AND w.warehouse_id = q.warehouse_id
    AND w.run_date = q.run_date
  LEFT JOIN warehouse_day_cost AS c
    ON c.workspace_id = q.workspace_id AND c.warehouse_id = q.warehouse_id
    AND c.usage_date = q.run_date
)
