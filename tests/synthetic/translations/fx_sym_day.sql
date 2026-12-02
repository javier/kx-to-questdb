-- HDB select of all columns: q prepends the virtual date column; derived from the designated timestamp.
-- time is q timespan combined with the partition date (TIMESTAMP_NS). latency stays LONG nanoseconds.
-- src char nulls were loaded as a space, matching q.
-- Single sym and single date: sym-major and time order coincide, ties keep load order.
SELECT CAST(timestamp_floor('d', time) AS DATE) AS date, time, sym, bid, ask, bsize, asize, src, latency, active
FROM fx
WHERE time IN '2026-07-02' AND sym = 'GBPUSD'
