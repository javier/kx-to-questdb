SELECT venue, sum(qty) AS qty
FROM orders
WHERE side = 'B' AND venue IN {venues}
GROUP BY venue
ORDER BY venue
