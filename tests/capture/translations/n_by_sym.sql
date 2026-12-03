-- keyed q result: one row per sym, sorted by sym
SELECT sym, count() AS n
FROM cap_trade
WHERE time IN '2026-07-01'
ORDER BY sym
