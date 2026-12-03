-- exec last price by sym returns a dictionary; capture recorded it as two columns, key and value
-- ("result": "key_value" in queries.jsonl). The last price per sym is the last row per sym.
-- exec by sorts the keys.
SELECT sym AS "key", price AS "value"
FROM cap_trade
WHERE time IN '2026-07-01'
LATEST ON time PARTITION BY sym
ORDER BY "key"
