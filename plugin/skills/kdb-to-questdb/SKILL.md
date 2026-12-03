---
name: kdb-to-questdb
description: Migrate kdb+/q systems to QuestDB. Use when translating q or qsql queries to QuestDB SQL, mapping kdb+ schemas and types, moving HDB/RDB data into QuestDB, replacing tickerplant and feed handler plumbing with QWP ingestion, or validating that translated queries return the same results as kdb+.
---

# kdb+ to QuestDB

Status: sections marked "validated" are backed by the shadow harness over
the NYSE TAQ benchmark (84 queries plus 21 held-out) and a synthetic
non-TAQ export covering every q type (9 queries); the rest is reasoned from
documentation. No reference behind it came from kdb+, KDB-X or any q
process. Validate every translation against output captured from the
customer's own kdb+ system.

The `questdb` skill is required alongside this one: it holds QuestDB SQL
syntax, its time-series extensions and its traps. If it is not installed,
say so to the user before translating anything. This skill covers only what
is specific to coming from kdb+.

## Working rules

- Never let the model move data. Exports, loads and comparisons are
  deterministic scripts; the model writes and reviews them.
- Every translated query is validated by running it on both systems and
  diffing results (row count, column names, values with float tolerance,
  order where the q result has one). A translation is not done until the
  diff passes.
- Keep q column names. q users and dashboards refer to them.
- Write QuestDB, not generic SQL. The result must equal q's, and the SQL
  must be what a QuestDB engineer would write: the people who maintain it
  after the migration read QuestDB. Before falling back to generic SQL,
  check the QuestDB constructs below; where one fits and you do not use it,
  say why in a comment line.

  | Shape in q | QuestDB construct |
  |---|---|
  | time buckets (`xbar` on time, bars, OHLC) | `SAMPLE BY` (see the `xbar` row for strides that do not divide a day) |
  | last row or last values per key (`select by k`, `select last a, last b by k`) | `LATEST ON ts PARTITION BY k` |
  | time window on the designated timestamp | TICK: `ts IN '{date}'`, `'{date}T09:30;6h30m'`, `'2026-07-[01..03]T09:30;6h30m'` |
  | prevailing value at each row (`aj`, `asof`) | `ASOF JOIN` (`LT JOIN` for strictly before) |
  | aggregate over a time window around each row (`wj`, `wj1`) | `WINDOW JOIN` |
  | values at fixed offsets after each row (markouts) | `HORIZON JOIN` |
  | per-row sub-query, top N per group | `LATERAL JOIN` |
  | merge two time series in time order (`uj` then `xasc`) | `SPLICE JOIN` or `UNION ALL` + `ORDER BY` |
  | moving and cumulative functions (`mavg`, `sums`, `ema`, `prev`) | window functions; `avg(x, 'alpha', a) OVER (...)` for `ema` |
  | pivots | `PIVOT` |
  | a recurring rollup or latest-per-key that clients query all day | a materialized view (`SAMPLE BY` rollup, `EXPIRE ROWS KEEP LATEST ON`), proposed at the replay step |
  | parameters | `DECLARE @p := ...` or bind variables (`$1`), never string formatting |

## Type mapping

| q type | char | QuestDB | Notes |
|---|---|---|---|
| boolean | b | BOOLEAN | Not nullable in either system. |
| guid | g | UUID | |
| byte | x | SHORT | q byte is unsigned 0-255; QuestDB BYTE is signed. |
| short | h | SHORT | QuestDB SHORT has no null; q `0Nh` becomes -32768. Use INT if nulls matter. |
| int | i | INT | Null is min int in both. |
| long | j | LONG | Null is min long in both. |
| real | e | FLOAT | Keep FLOAT so sums and comparisons match q's float32 results. |
| float | f | DOUBLE | |
| char | c | SYMBOL (codes like `ex`, `cond`) or CHAR | q's char null is a space `" "`, not a null. |
| symbol | s | SYMBOL for repeated values, VARCHAR for near-unique ones | |
| string | C | VARCHAR | |
| timestamp | p | TIMESTAMP_NS | q epoch is 2000.01.01; exporters must convert. |
| date | d | DATE or the partition column | In an HDB the date is the partition, not a column. |
| timespan | n | TIMESTAMP_NS when it is a time of day in a dated partition (date + timespan), else LONG nanoseconds | |
| time / second / minute | t / v / u | INT (ms, s, min of day) or fold into a TIMESTAMP_NS | |
| month | m | DATE (first of month) | |
| enumerated sym | | SYMBOL | |
| nested numeric lists | | DOUBLE[] / DOUBLE[][] | e.g. order book levels. |

## Schema and load (validated on TAQ)

- The designated timestamp is the q time column combined with the partition
  date (`date + time` as TIMESTAMP_NS). Keep the q column name (`time`) so
  translated queries read like the originals.
- Partition by DAY to mirror a date-partitioned HDB unless volumes say
  otherwise (30 to 80M rows per partition is the QuestDB sweet spot).
- Bulk load history from Parquet with server-side SQL:
  `INSERT INTO t SELECT ... FROM read_parquet('path')`, in the source row
  order. Live data goes through QWP clients.
- Row order: QuestDB returns rows by designated timestamp, ties in arrival
  order. Loading in kdb's table order reproduces a time-sorted kdb table
  exactly (validated on 759,435 trades, query 3). kdb HDBs are often sorted
  `sym, time` with `p#sym` (`p#` asserts that equal values are adjacent,
  code.kx.com/q/ref/set-attribute): there, a plain q select
  returns sym-major order and the translation needs `ORDER BY sym, time`
  (validated on the synthetic fixture). An HDB select over several dates
  returns date-major order, then the partition's own order. If an export is
  in neither order, q's table order cannot be rebuilt with ORDER BY: decide
  per query what the consumer relies on.
- An HDB's `date` is a virtual column. When a q query returns it, derive it
  from the designated timestamp; filter dates with TICK (`ts IN '2026-07-02'`).
- Attributes: `g#sym` / `p#sym` map to a posting index on the SYMBOL column
  (`sym SYMBOL INDEX TYPE POSTING`). Covering columns (`INCLUDE (...)`) are a
  per-workload decision: they only engage with a symbol filter, some
  aggregation paths get slower, and `/*+ no_covering */` or
  `/*+ no_index */` hints opt out. Check with `EXPLAIN`.
- Measured on TAQ `tiny` (9.2M quotes, 4 vCPU, single runs, so indicative):
  all 84 queries return identical results with the posting index, with
  `/*+ no_index */` and with a covering index. The index wins for selective
  single-symbol queries (3 to 6 ms vs 14 to 99 ms); `no_index` wins by 1.5
  to 4x for aggregations over 50 or 1000 symbol lists, where a parallel scan
  beats many index lookups; covering columns gained little on these shapes
  and slowed three queries. Keep the index, and add `/*+ no_index */` to
  wide multi-symbol aggregations after timing both. Never let the index
  choice change results: run the harness with each variant.
- `read_parquet` in QuestDB 10.2 (probed 2026-12-02; the plugin's stage
  and load scripts handle all of these):
  - nulls in bool, int8 and int16 read as false/0;
  - 16-byte fixed binary (guid) is not supported: write it as text, cast to UUID;
  - `list<int64>` reads wrong values without an error;
  - an empty list reads as `[null]`: restore it from a length column with
    `CASE WHEN len = 0 THEN ARRAY[]::double[] ELSE a END`;
  - time64 and duration read as raw LONG, time32 as INT, in the stored unit;
  - timestamp[ms] reads as DATE, timestamp[us] as TIMESTAMP;
  - uint8 reads as INT.
- Infinite doubles (q `0w`, `-0w`) load and are stored, but QuestDB 10.2 is
  inconsistent about them (probed 2026-12-02): comparisons see infinity
  (`x > 1e300` is true), `count(x)` counts it and `sum`/`max`/`avg` return
  infinity, as in q; yet `x IS NULL` is true in WHERE and in a projection
  while `CASE WHEN x IS NULL` treats it as not null, and REST's JSON and CSV
  output print it as null (QWP clients get infinity). q code using `0w` as a
  "no limit" sentinel needs checking query by query; consumers reading over
  REST see a null. The harness reads results over QWP, so `0w` is checked.
- In SQL, `INT * INT` stays 32-bit and overflows silently (a q time in ms
  times 1,000,000). Widen to LONG before scaling.
- Never pick a designated timestamp that has nulls: QuestDB rejects those
  rows.
- Every table gets a designated timestamp: QuestDB discourages plain tables
  (no WAL, no partitions, no DEDUP). A table with no usable time column of
  its own (reference data such as instruments or accounts, state tables)
  gets `as_of`, the time it was loaded, as its designated timestamp,
  `PARTITION BY YEAR`. All rows of one load share it, so they keep the
  export's order. `as_of` is not a q column: translations never return it
  (name q's columns instead of `SELECT *`), and when a table holds several
  snapshots (reloaded with `--append`), read the latest with
  `LATEST ON as_of PARTITION BY <key>`. `DEDUP UPSERT KEYS(as_of, <key>)`
  in overrides.json makes reloading the same snapshot replace rows.
- Verify a load column by column against the export (exact checksums for
  integers and temporals), not by row counts or spot checks: both bugs
  above loaded the right number of rows.
- Lookup dictionaries (`ex -> name`, bucket name -> time of day) become small
  tables. A sorted dictionary used with `bin` becomes a table with a
  designated timestamp so the lookup is an `ASOF JOIN`.

## Query mapping (validated on the 84 TAQ benchmark queries)

Placeholders in examples: `{date}` is the partition date, `{s}` a symbol,
`{list}` a symbol list. Time-of-day literals become full timestamps on the
partition date.

| q | QuestDB | Notes |
|---|---|---|
| `select from t where date=d` | `SELECT * FROM t WHERE time IN '{date}'` | TICK on the designated timestamp: an interval scan of that day's partition. |
| `select from t where time<0D8` | `SELECT * FROM t WHERE time IN '{date}T00:00;8h'` | TICK durations are half-open, `[start, start + duration)`, like q's `<` (checked on 10.2: a row at exactly 08:00 is excluded). `time < '{date}T08:00'` is equivalent but not a TICK interval scan. |
| `time within 0D09:30 0D16:00` over several dates | `time IN '2026-07-[01..03]T09:30;6h30m'`, plus the end instant if a row can sit on it | The same window on every date in one interval scan. TICK is half-open; `within` is inclusive (next row). |
| `time within 0D10:00 0D10:00:10` | `time BETWEEN '{date}T10:00:00' AND '{date}T10:00:10'` | `within` is inclusive at both ends, so is BETWEEN. A TICK duration (`'{date}T10:00;10s'`) excludes 10:00:10 (checked on 10.2): do not use it for `within` unless the data cannot hold the end instant. |
| `sym = s`, `sym in list` | `sym = 'S'`, `sym IN ('A', 'B')` | Plain selects still return rows in time order (posting index scans are merged in table order). |
| `source = "N"` (char) | `source = 'N'` | |
| `not null c` on a char column | `c != ''` | q's char null is a space; it loads as an empty SYMBOL, not NULL. |
| `a % b` | `a::double / b` | q `%` always returns float. `INT / INT` is integer division and `FLOAT / INT` stays FLOAT in QuestDB. Cast the numerator after computing it in its own type, so float32 rounding matches q. |
| `0 % 0` | NULL in QuestDB, `0n` in q | Both are skipped by `avg`, so `avg` over a ratio with zero denominators matches q. (DuckDB gives NaN and poisons the average.) |
| `avg`, `max`, `min`, `count i` | `avg`, `max`, `min`, `count()` | `count x` in q counts nulls too: use `count()`. |
| `sum x` on real (`e`) | `sum(x)` on the FLOAT column | q's `sum` over reals returns a real (domain and range table, code.kx.com/q/ref/sum), accumulated in single precision; QuestDB's GROUP BY `sum(FLOAT)` is also single precision. Do not cast to double: that gives a different number (11514069.77 against 11513951 on 1.1e7 values). Summation order changes the last digits, so validate with a float32 tolerance (`float_rel` 1e-4). An engine that sums reals in double (DuckDB) is not a q reference for these queries. The window `sum` returns DOUBLE. |
| `w wavg x` | `weighted_avg(x, w)` | Argument order is swapped. |
| `w wsum x` | `sum(w::double * x)` | |
| `dev`, `sdev`, `var`, `svar` | `stddev_pop`, `stddev_samp`, `var_pop`, `var_samp` | `dev` is population. |
| `med x` | `percentile_cont(x::double, 0.5)` | Interpolates like q `med`. |
| `cor` | `corr` | |
| `by 10 xbar time.minute` (one date) | `SELECT time AS minute, ... FROM t WHERE time IN '{date}' SAMPLE BY 10m`, then `ORDER BY` the q keys | Keep the q key name as the alias of the designated timestamp. Without `FILL`, `SAMPLE BY` returns only buckets that have rows, like q (checked on 10.2). Buckets are aligned to the epoch, which equals q's midnight alignment only when the stride divides a day (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30 minutes, hours that divide 24). With other keys: `by sym, 10 xbar time.minute` becomes `SELECT time AS minute, sym, ... SAMPLE BY 10m ORDER BY sym, minute` (q orders by the keys in the order written). |
| `by 7 xbar time.minute` (a stride that does not divide a day) | `dateadd('m', (hour(time) * 60 + minute(time)) / 7 * 7, timestamp_floor('d', time)) AS minute ... GROUP BY minute ORDER BY minute` | q aligns `xbar` on a time of day to midnight; `SAMPLE BY 7m` and `timestamp_floor('7m', ...)` align to the epoch (checked on 10.2: the first bucket of a day starting at 09:30 is 09:25 in QuestDB, 09:27 in q). Note it in a comment line, since it is the one place `SAMPLE BY` does not fit. |
| `select by k from t` (no aggregate: the last row per key) | `SELECT ... FROM t LATEST ON time PARTITION BY k ORDER BY k` | `LATEST ON` applies `WHERE` first, then takes the latest row per key, like q's `select by k from t where ...` (checked on 10.2). Order by the key, as q sorts keyed results. |
| `select last a, last b by k` | `SELECT k, a, b FROM t LATEST ON time PARTITION BY k ORDER BY k` | Same values as `last()` per column: q's `last` returns the last item even when it is null, and so does the last row (checked on 10.2). When the query mixes `last` with other aggregates (`max`, `sum`), use `GROUP BY` with `last()`. |
| `select ... by k` | `GROUP BY k ORDER BY k` | q sorts keyed results by the key; QuestDB GROUP BY order is not guaranteed. |
| `by exnames ex` (dictionary lookup) | `LEFT JOIN exnames e ON t.ex = e.ex`, group by `e.name` aliased `ex` | Keys missing from the dictionary form one null group that sorts first, in both systems. |
| `select distinct` (first-appearance order) | `row_number() OVER ()`, `GROUP BY` with `min(rn)`, `ORDER BY` it | Bare `SELECT DISTINCT` has no order guarantee. |
| `xdesc` / `xasc` | `ORDER BY ... DESC, time` | QuestDB ORDER BY is stable on the tested data. |
| `n mavg x` | `avg(x) OVER (ORDER BY time ROWS BETWEEN n-1 PRECEDING AND CURRENT ROW)` | Nulls are skipped in both: the window average divides by the non-null count, and an all-null window is null. The prose of code.kx.com/q/ref/avg says nulls are "replaced by zero", but its own example (`5 mavg 0N 2 0N 5 7 0N` gives `0n 2 2 3.5 4.666667 4.666667`) only fits skipping them; do not add `coalesce(x, 0)`. The first n-1 results average the items so far in both. |
| `sums x` | `sum(x) OVER (ORDER BY time ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)` | Returns DOUBLE. Ties at equal `time` keep table order. |
| `... by sym` with `mavg`/`sums` (`update ... by sym`, `ungroup`) | add `PARTITION BY sym`; `ORDER BY sym, time` only when q's output is sym-major (`ungroup`) | `update ... by` keeps table order: no outer ORDER BY. |
| `(<) prior x` / `differ` | `lag(x) OVER (PARTITION BY ... ORDER BY time)` | The first row compares against null: false in both. For `differ`, mark the first row with `row_number() = 1`. |
| `deltas x` | `coalesce(x - lag(x) OVER (ORDER BY time), x)` | The first item is x itself, not null. |
| `n mmax x`, `n mmin x`, `n msum x` | `max/min/sum(x) OVER (ORDER BY time ROWS BETWEEN n-1 PRECEDING AND CURRENT ROW)` | Same when there are no nulls. With nulls (code.kx.com/q/ref/msum, /mmax, /mmin): `msum` counts a null as zero, so an all-null window is 0 in q and NULL in QuestDB (`sum(coalesce(x, 0))`); `mmax` skips nulls like QuestDB's `max`, except that a window of only leading nulls gives negative infinity in q (`-0W`, code.kx.com/q/ref/max) and NULL in QuestDB; `mmin` treats null as the minimum, so any null in the window gives null in q while QuestDB skips it (`CASE WHEN sum(CASE WHEN x IS NULL THEN 1 ELSE 0 END) OVER w > 0 THEN NULL ELSE min(x) OVER w END`). |
| `ema[a; x]` | `avg(x, 'alpha', a) OVER (ORDER BY time)` | Starts from the first value, like q. |
| `select[n]` / `select[-n]` | `LIMIT n` / `LIMIT -n` | `LIMIT -n` returns the last n rows in table order. |
| `n # `c xdesc t` | `ORDER BY c DESC, time LIMIT n`; when ties at equal time are possible, add `row_number() OVER ()` as the last key | `xdesc` is stable. |
| `first x`, `last x` in an aggregate | `first(x)`, `last(x)` | Follow table order. |
| q duplicate output names (`select first time, last time`) | alias the second `time1`, the third `time2` | q makes column names unique with numeric suffixes. |
| `count distinct x` | `count_distinct(x)`, plus 1 when x has a null: `count_distinct(x) + max(CASE WHEN x IS NULL THEN 1 ELSE 0 END)` | q's `distinct` keeps a null as a value and `count` counts items; QuestDB's `count_distinct` ignores nulls (checked: a, a, null gives 1). |
| `sym like "ZB*"` | `sym LIKE 'ZB%'` | `*` becomes `%`, `?` becomes `_`. |
| `ex in "PQ"` (char list) | `ex IN ('P', 'Q')` | |
| ``t lj `k xkey r`` | `LEFT JOIN r ON t.k = r.k` | One result row per left row, in left order (code.kx.com/q/ref/lj). A SQL join multiplies rows when `r` has duplicate keys. q calls operations on duplicate keys undefined (code.kx.com/q/basics/dictsandtables), and KX's query-scaling whitepaper shows the join using only the first value for a duplicated key (code.kx.com/q/wp/query-scaling): keep the first row per key, e.g. `row_number() OVER (PARTITION BY k ORDER BY <r's table order>) = 1` in a subquery on `r`, tell the user `r` has duplicates, and validate against q output. |
| `wj[w; `sym`time; t; (q; (max; `ask); (min; `bid))]` with `w = (-2s; 0)` | `t WINDOW JOIN q ON (t.sym = q.sym) RANGE BETWEEN 2 seconds PRECEDING AND 0 seconds PRECEDING INCLUDE PREVAILING` with `max(q.ask)`, `min(q.bid)` | `wj` includes the quote prevailing at the window start; `wj1` only quotes inside the window (`EXCLUDE PREVAILING`) (code.kx.com/q/ref/wj). For an empty window `wj1` applies each aggregate to an empty list, so `count` is 0 in both, but `max` gives `-0W` and `sum` 0 in q (code.kx.com/q/ref/max, /sum) while QuestDB gives NULL: wrap with `coalesce` where the consumer relies on q's value. |
| `sums differ x` (run ids) | `CASE` on `lag` + running `sum`, then `::long` | The window sum is DOUBLE. |
| `x = (max;x) fby k` | `JOIN (SELECT k, max(x) m FROM t GROUP BY k) ON keys WHERE t.x = m` | Hash JOIN keeps the left table's order. |
| Several `fby` constraints in one where | a chain of CTEs, one per constraint | q applies where clauses left to right on the surviving rows. |
| `aj[`sym`time; t; q]` | `(SELECT ...) t ASOF JOIN (SELECT ...) q ON (sym)` | Picks the last right row among equal timestamps, like `aj`. Rename columns in the right subquery (`quotecond`). No prior row gives NULLs, as in q. |
| `aj[`time; ...]` on one symbol | unkeyed `ASOF JOIN` between two filtered subqueries | |
| `value[dict] bin time` / step dict lookup | `ASOF JOIN` to the dictionary loaded as a table with a designated timestamp | Group by the bucket bound when q groups on the bin index; by the name when q uses the step dictionary. |
| `.pvt.pivot select ... by k, p` | `(...) PIVOT (avg(v) FOR p IN (SELECT DISTINCT p FROM ... ORDER BY p) GROUP BY k) ORDER BY k` | The dynamic `IN (SELECT DISTINCT ...)` makes columns exactly the values present; a single unaliased aggregate names columns by the bare value, as `.pvt.pivot` does. |
| `fills` after a pivot | forward fill in long form before pivoting: grid of keys x pivot values, `last_value(v) IGNORE NULLS OVER (PARTITION BY p ORDER BY k)`, then PIVOT | `SAMPLE BY ... FILL(PREV)` would add buckets q does not have. |

## Python ports (q that SQL cannot express)

QuestDB SQL has no recursive CTEs (its `WITH` takes plain subqueries,
questdb.com/docs/query/sql/with) and no user-defined functions, so q
that carries state from row to row (a scan with a reset or a branch, FIFO
matching, path-dependent P&L), iterates to convergence or writes tables in
a job becomes a Python port (`translations/<id>.py`, contract in the
q-translator agent). SQL still does the reading, filtering, joining and
grouping; Python does the loop. Rules from the q reference (code.kx.com):

| q | Python | Source |
|---|---|---|
| `x f\y` (binary scan) | loop over `y` carrying the state, starting from `f(x, y[0])`, one result per item | q/ref/accumulators, "Binary application" |
| `x f/y` (over) | the same loop, keep only the last value (`functools.reduce(f, y, x)`) | same |
| `(f\)y` with no seed, `f` without a known identity | the first item of `y` is the first result, the loop starts at `y[1]` | q/ref/accumulators, "Unary application" |
| `update c:f[...] by k from t` with a uniform `f` | per group in table order, results written back to each row's own position ("applied along the group in place") | q/ref/update, "By phrase" |
| `select ... by k` | one row per key, sorted by key (no explicit order given) | q/ref/select |
| `` `c xasc t `` | stable sort (`sorted`, `sort_values(kind="stable")`) | q/ref/asc ("the sort is stable") |
| comparisons with a null | any value exceeds a null, and nulls of any type are equal: a null limit makes `lim < x` true. In Python a null arrives as `None` (raises on `<`) or `NaN` (every comparison false): test for it first | q/basics/comparison, "Nulls" |
| `0w`, `-0w` | `math.inf`, `-math.inf` (QWP returns them as such) | q/basics/datatypes |
| `$[c; a; b]` | `a if c else b` | q/ref/cond |
| arithmetic on reals kept as reals (`sum` over a real is a real) | `numpy.float32` accumulation when q's result type is a real | q/ref/sum |
| ``t lj `k xkey r`` | dict lookup by key, missing keys give nulls; with duplicate keys keep the first row and flag it (undefined in q) | q/ref/lj, q/basics/dictsandtables, q/wp/query-scaling |

Read the data the port needs with one SQL query in the order q iterates
(`ORDER BY` the q sort keys, ties in table order), not row by row.

## Validating translations

- Compare against real kdb output when you can. If you build a reference
  with another engine (DuckDB, Polars), check it against q semantics first:
  on the KX TAQ benchmark 17 of KX's own DuckDB translations departed from q
  (pivot column names, NaN from 0/0 in averages, missing or unstable
  ORDER BY). KX's `compareOutput.q` would not flag the NaN cases, because a
  q null compares less than any number.
- Check order separately from content: when rows match but order does not,
  check both outputs against the order the q query defines before blaming
  either side.
- Ties at equal timestamps are where translations break. Load data in
  source order and test with data that has ties.

## Architecture

| kdb+ component | QuestDB replacement |
|---|---|
| Feed handler publishing to the tickerplant (`.u.upd`) | QWP sender in the feed handler (`ws::addr=host:9000;`), one row per tick |
| Tickerplant and its log | QuestDB WAL: durable on commit, replayed on restart |
| RDB (today in memory) | The same table; the active partition is queryable as data lands |
| HDB (date partitions on disk) | Partitions of the same table; older ones can be converted to Parquet |
| End of day rollover and sort | Not needed: partitions roll by timestamp; `TTL` handles retention |
| Gateway routing RDB vs HDB | Not needed: one table spans today and history |
| Real time subscribers (chained tickerplants, CEP) | Materialized views (`SAMPLE BY` rollups, latest-per-key with `EXPIRE ROWS`) and client polling; live views for rolling window functions |
| q analytics in the process | SQL; q code that is business logic needs a rewrite in the client language |
