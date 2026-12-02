-- lj keeps the left keyed table (sorted by sym); syms missing from instruments get nulls.
-- instruments sym is unique, so no dedup of the right side is needed.
SELECT c.sym, c.n, i.name, i.lot
FROM (SELECT sym, count() AS n FROM fx WHERE time IN '2026-07-02' GROUP BY sym) c
LEFT JOIN instruments i ON c.sym = i.sym
ORDER BY c.sym
