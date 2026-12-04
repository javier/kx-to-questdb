-- .api.trades[2026.07.02;`AAPL]: the day's rows for one sym. date is the HDB's
-- virtual partition column, taken from the designated timestamp; within one
-- sym the parted HDB's table order is time order.
SELECT CAST(timestamp_floor('d', time) AS DATE) AS date, sym, time, price, size, cond
FROM pq_trade
WHERE time IN '2026-07-02' AND sym = 'AAPL'
