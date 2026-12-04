-- .api.daily[2026.07.02]: count, volume and size-weighted price per sym.
-- The entitlement filter (.util.allowed) is access control, mapped by the
-- permissions step, not translated. Keyed q result: sorted by sym.
SELECT sym, count() AS n, sum(size) AS vol, sum(size * price) / sum(size) AS vwap
FROM pq_trade
WHERE time IN '2026-07-02'
ORDER BY sym
