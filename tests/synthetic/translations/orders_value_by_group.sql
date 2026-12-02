-- sample is real (FLOAT): q's sum over reals returns a real, so keep the FLOAT sum.
-- offset is q short loaded as INT (it has nulls); the null key sorts first in both systems.
SELECT "offset", sum("sample") AS "sample"
FROM orders
GROUP BY "offset"
ORDER BY "offset"
