-- keyed q result: one row per sym, sorted by sym
SELECT sym, count() AS n FROM cap_trade WHERE time IN {shadow_date} ORDER BY sym
