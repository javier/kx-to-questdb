-- .risk.limits[]: the accounts table. It has no time column, so it was loaded
-- with as_of (load time); the latest snapshot per user is the q table.
SELECT "user", desk, "limit"
FROM pq_accounts
LATEST ON as_of PARTITION BY "user"
ORDER BY "user"
