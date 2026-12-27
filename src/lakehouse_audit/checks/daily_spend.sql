{priced_usage}
SELECT usage_date, SUM(cost) AS cost
FROM priced_usage
GROUP BY usage_date
ORDER BY usage_date
