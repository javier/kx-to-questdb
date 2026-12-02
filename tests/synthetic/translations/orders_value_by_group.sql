-- value is real (FLOAT): sum in double to avoid float32 accumulation drift.
-- group is q short loaded as INT; the null key sorts first in both systems.
SELECT "group", sum("value"::double) AS "value"
FROM orders
GROUP BY "group"
ORDER BY "group"
