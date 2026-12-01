# Held-out translations without the migration skill: notes

All 21 queries translated and run against the QuestDB 10.2 instance
(freqInstr=ZSL, infreqInstr=ZJK, tiny parameter lists). None skipped.

General rules applied:

- q `select ... by k` becomes `GROUP BY k ORDER BY k`; the key columns are output columns.
- Unnamed q columns take the name of the column they come from (`last price` -> `price`,
  `avg price` -> `price`). Duplicate names get a `1` suffix (KX qSQL docs: "If a computed
  name is already in use, q suffixes it with 1, 2, and so on").
- Plain selects need no ORDER BY: QuestDB returns rows in `time` order, ties in arrival
  order, which is the kdb table order.
- `{date}` is only used where the q query filters on a time of day.

| idx | q construct | QuestDB mapping | Doubts |
|---|---|---|---|
| 1 | `last price, last time by sym` | `last(price) AS price, last(time) AS time ... GROUP BY sym ORDER BY sym` | None. |
| 2 | `size wavg price`, `count i` | `sum(size*price)/sum(size)` in DOUBLE, `count()` | No null size or price in the data, so q's null handling in `wavg` does not matter. |
| 3 | `select from trade where sym=x, size>1000` | `SELECT * ... WHERE sym = x AND size > 1000` | Assumes the kdb table has the same column set (no `date` column, since the benchmark loads one partition in memory). |
| 4 | `select[5]` | `LIMIT 5` | None. |
| 5 | `select[-5]` | `LIMIT -5` (last five, still in ascending time order) | None. |
| 6 | `5 # \`size xdesc` (stable sort) | `ORDER BY size DESC, time LIMIT 5` | The five largest trades are an exact five-way tie (ZTS, 1458594) with distinct times, so `time` reproduces the stable order. |
| 7 | `by 5 xbar time.minute`, OHLC | `SAMPLE BY 5m`, `time AS minute` | Key column named `minute`; values are bucket start timestamps (time of day matches). |
| 8 | `avg ask - bid` (right to left), `bid > 0e, ask > bid` | `avg(ask - bid) ... GROUP BY sym ORDER BY sym` | None. |
| 9 | `deltas price` (first item is the price) | `price - lag(price, 1, 0::float) OVER (ORDER BY time)` | Value is DOUBLE in QuestDB and REAL in q; the difference is within tolerance. |
| 10 | `10 mmax`, `10 mmin` | `max/min(price) OVER (ORDER BY time ROWS BETWEEN 9 PRECEDING AND CURRENT ROW)` | Checked against a Python reimplementation (difference 1.8e-6, which is float-to-double rounding). |
| 11 | `ema[0.1; price]` | `avg(price, 'alpha', 0.1) OVER (ORDER BY time)` | Seeded with the first price, as q does; checked against the recurrence (difference 2e-8). |
| 12 | `count i by ex where time within 0D09:30 0D16:00` | `time BETWEEN '{date}T09:30' AND '{date}T16:00'` (inclusive like `within`) | None. |
| 13 | `count distinct sym` | `count_distinct(sym) AS n` | None. |
| 14 | `lj \`sym xkey master` | `LEFT JOIN master m ON t.sym = m.sym` | master has unique syms. Row order checked identical to a plain scan of trade. |
| 15 | `wj` with window `(time-2s; time)`, `(max;ask)`, `(min;bid)` | `WINDOW JOIN quote ON (sym) RANGE BETWEEN 2 seconds PRECEDING AND 0 seconds FOLLOWING INCLUDE PREVAILING` | Checked row by row against a Python reimplementation of q's `bin`-based window (0 mismatches). Every trade has a prevailing quote, so q's -0w/0w for empty windows does not arise. When several quotes share the exact window start time, q's `bin` keeps only the last of them; this does not occur here. |
| 16 | `sym like "ZB*"` | `sym LIKE 'ZB%'` (case-sensitive) | None. |
| 17 | `avg price by sym, ex ... ex in "PQ"` | `avg(price) AS price ... GROUP BY sym, ex ORDER BY sym, ex` | None. |
| 18 | `bid > ask` | Same filter | Many rows have ask = 0; q keeps them too. |
| 19 | `by sym, 30 xbar time.second` | `SAMPLE BY 30s`, `time AS second`, `ORDER BY sym, second` | `sum size` is REAL in q and the values are within tolerance. |
| 20 | `first time, last time, n: count i by sym` | `first(time) AS time, last(time) AS time1` | Relies on q's duplicate-name rule (second `time` becomes `time1`). |
| 21 | `size = (max;size) fby sym, ex = "P"` (where clauses apply left to right) | `max(size) OVER (PARTITION BY sym)` in a subquery, then `size = mx AND ex = 'P'` | The max is taken over all exchanges, as in q. A cross-check with a GROUP BY join gives the same 37 rows, in time order with no ties. |
