-- Keyed result: q sorts by the key.
SELECT sym, count() AS n, avg(ask - bid) AS avgSpread, max(ask) AS maxAsk
FROM fx
GROUP BY sym
ORDER BY sym
