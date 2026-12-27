{priced_usage}
SELECT
  billing_origin_product AS product,
  SUM(cost) AS cost,
  SUM(CASE WHEN unit_price IS NULL THEN quantity ELSE 0 END) AS unpriced_quantity
FROM priced_usage
GROUP BY billing_origin_product
ORDER BY cost DESC
