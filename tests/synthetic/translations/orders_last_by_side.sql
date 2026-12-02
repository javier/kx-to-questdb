-- last follows table order (ts order, ties in load order).
SELECT side, last("order") AS "order", last(ts) AS ts, last(settle) AS settle
FROM orders
GROUP BY side
ORDER BY side
