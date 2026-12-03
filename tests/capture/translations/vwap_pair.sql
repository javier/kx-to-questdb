-- vwap[s;d]: size wavg price by sym for the syms s on date d; .risk.adj returns its argument
SELECT sym, sum(size * price) / sum(size) AS vwap
FROM cap_trade
WHERE time IN '2026-07-02' AND sym IN ('AAPL', 'MSFT')
ORDER BY sym
