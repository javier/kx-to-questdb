-- the window: from the start of its day up to (not including) its end
SELECT sym, count() AS n, sum(size) AS vol
FROM pq_trade
WHERE time >= {shadow_date} AND time < {shadow_to}
ORDER BY sym
