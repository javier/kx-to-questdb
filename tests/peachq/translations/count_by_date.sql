-- select n:count i by date from pq_trade: rows per day partition.
SELECT CAST(time AS DATE) AS date, n
FROM (SELECT time, count() AS n FROM pq_trade SAMPLE BY 1d)
