-- select last order, last ts, last settle by side: every column is the last one,
-- which is the last row per side. LATEST ON keeps it, ties at equal ts in load
-- order (q table order). q sorts the keyed result by side.
SELECT side, "order", ts, settle
FROM orders
LATEST ON ts PARTITION BY side
ORDER BY side
