-- time is q time combined with the date as TIMESTAMP_NS; table is in time order.
SELECT time, price, size
FROM ticks
WHERE sym = 'USDJPY' AND buy
