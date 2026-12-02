-- (select n:count i by user from executions) lj `user xkey accounts -> GROUP BY
-- user, LEFT JOIN accounts (user is unique there), sorted by the key as q's
-- keyed result is. acc-005 has no account: q gives an empty string and nulls,
-- QuestDB gives NULLs. accounts.limit holds a q 0w (acc-002), which QuestDB
-- stores but prints as an empty cell.
WITH f AS (
  SELECT user, count() AS n FROM executions GROUP BY user
)
SELECT f.user, f.n, a.name, a."limit", a."date"
FROM f
LEFT JOIN accounts a ON f.user = a.user
ORDER BY f.user
