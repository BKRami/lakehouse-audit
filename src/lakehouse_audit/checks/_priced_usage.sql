-- Shared CTE. Summing usage_quantity nets out RETRACTION rows, so record_type is not filtered.
-- Cost is the DBU list price. On classic compute the cloud provider's VM bill is NOT included.
WITH priced_usage AS (
  SELECT
    u.workspace_id,
    u.sku_name,
    u.cloud,
    u.usage_unit,
    u.usage_date,
    u.usage_end_time,
    u.billing_origin_product,
    u.custom_tags,
    u.usage_metadata.cluster_id AS cluster_id,
    u.usage_metadata.job_id AS job_id,
    u.usage_metadata.job_run_id AS job_run_id,
    u.usage_metadata.warehouse_id AS warehouse_id,
    CAST(u.usage_quantity AS DOUBLE) AS quantity,
    CAST(p.pricing.effective_list.default AS DOUBLE) * {price_factor} AS unit_price,
    CAST(u.usage_quantity AS DOUBLE)
      * CAST(p.pricing.effective_list.default AS DOUBLE) * {price_factor} AS cost
  FROM system.billing.usage AS u
  LEFT JOIN system.billing.list_prices AS p
    ON p.sku_name = u.sku_name
    AND p.cloud = u.cloud
    AND p.usage_unit = u.usage_unit
    AND p.currency_code = 'USD'
    AND u.usage_end_time >= p.price_start_time
    AND (p.price_end_time IS NULL OR u.usage_end_time < p.price_end_time)
  WHERE u.usage_date >= CAST('{start_date}' AS DATE)
    AND u.usage_date < CAST('{end_date}' AS DATE)
)
