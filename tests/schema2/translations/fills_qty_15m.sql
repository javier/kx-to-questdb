-- ts.minute is the minute of day (q minute type), so 15 xbar buckets merge
-- across dates: group on the minute of day, not timestamp_floor.
-- idiom: not SAMPLE BY, which buckets each date separately; q merges the dates.
-- The key is returned as a time of day on 1970-01-01 (a dateless q minute
-- matches any value with the same time of day).
-- sum over real: q returns a real, so keep the FLOAT sum. Keyed result sorted by the key.
WITH b AS (
  SELECT (((hour(ts) * 60 + minute(ts)) / 15) * 15)::long AS m, qty
  FROM executions
)
SELECT dateadd('m', m::int, '1970-01-01T00:00:00.000000Z'::timestamp) AS minute,
       sum(qty) AS qty
FROM b
GROUP BY m
ORDER BY m
