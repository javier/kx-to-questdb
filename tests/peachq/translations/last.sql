-- .api.last[2026.07.02]: q's last of each column by sym is the sym's last row.
SELECT sym, time, price
FROM pq_trade
WHERE time IN '2026-07-02'
LATEST ON time PARTITION BY sym
ORDER BY sym
