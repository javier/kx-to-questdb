-- qty wavg price = sum(qty*price) % sum qty; qty is real, widened to double
-- (no nulls in qty or price). count i counts rows. q sum skips null fees and
-- returns 0 for an all-null group, QuestDB returns NULL: coalesce to 0.
-- Keyed result: q sorts by the keys.
SELECT user, tradeDate,
       sum(qty::double * price) / sum(qty::double) AS vwap,
       count() AS n,
       coalesce(sum(fee), 0.0) AS fees
FROM executions
WHERE liquidity = 'T'
GROUP BY user, tradeDate
ORDER BY user, tradeDate
