-- the window: from the start of its day up to (not including) its end
SELECT sym, count() AS n, sum(price) AS px
FROM cap_trade
WHERE time >= {shadow_date} AND time < {shadow_to}
ORDER BY sym
