-- q like "A1*" -> LIKE 'A1%' (case-sensitive in both). fills is loaded in its
-- ts-sorted table order, so the designated timestamp order is q's order.
SELECT ts, orderId, qty
FROM executions
WHERE orderId LIKE 'A1%'
