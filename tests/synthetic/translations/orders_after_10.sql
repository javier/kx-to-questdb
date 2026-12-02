SELECT venue, count() AS n
FROM orders
WHERE ts IN '2026-07-01' AND ts >= '2026-07-01T10:00:00'
GROUP BY venue
ORDER BY venue
