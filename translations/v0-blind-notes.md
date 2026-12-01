# v0 blind translation notes (kdb.psv to QuestDB SQL)

Target: QuestDB 10.2 at the PoC instance, one day of TAQ (2026-07-01).
All 84 queries are translated and none are skipped. Each ran at least once against the instance
with the tiny parameter files (freqInstr=ZSL, infreqInstr=ZJK, full 50 and 1000 symbol lists).
Where I could, I checked results against a Python emulation of q semantics built from the raw
rows: 28, 29, 44, 48, 49, 56, 58, 59, 60, 61, 62, 70, 72 and 82 match. 72 matched except for a
float32 `sum size` rounding, covered below.

## Schema facts that drive the mapping

- `trade.size`, `trade.price`, `quote.bid`, `quote.ask` are FLOAT (q real `e`). `bsize`/`asize`
  are INT. `corr` is INT in trade (q short) and SYMBOL in quote.
- QuestDB arithmetic types follow q: INT*FLOAT gives FLOAT, FLOAT+FLOAT gives FLOAT,
  `sum(float)` gives FLOAT, `avg(float)` gives DOUBLE and `max/min(float)` give FLOAT
  (checked with `typeOf`). One difference matters: q `%` always returns a double, but
  QuestDB `FLOAT / INT` returns FLOAT. Every q `%` becomes `(<expr>)::double / <den>`, with
  the cast applied after the float32 numerator is computed, so the q rounding is kept.
  INT / INT is integer division in QuestDB, so `(bsize - asize)::double / (bsize + asize)`.
- Division by zero (0/0 or x/0 on doubles) gives NULL in QuestDB. q gives 0n (null) for 0%0,
  and `avg`/`mavg` skip nulls in both systems.
- kdb char columns (`stop`, `source`, `ex`, `shortSaleRestrictionIndicator`) are SYMBOL. The q
  null char `" "` is stored as the empty string `''`, not SQL NULL. So `not null stop` maps
  to `stop != ''`. I checked this: 336950 rows, the same as `stop = 'N'`.
- `exnames` has no rows for the trade/quote exchanges G, H and U. In q, `exnames ex` gives a
  null symbol for them, so they form one null group that sorts first. A `LEFT JOIN exnames`
  plus `GROUP BY e.name` reproduces this, and QuestDB `ORDER BY` on VARCHAR also puts NULL first.
  q sorts symbols by ASCII, so 'NYSE National' sorts before 'New York...', and QuestDB
  VARCHAR/SYMBOL ordering matches.

## Row order findings (important for the skill)

- A plain filtered select (including `sym IN (...)`, which plans as `FilterOnValues`
  "Table-order scan") returns rows in table order, ties included. I checked 7, 8, 18 and 19
  against a full scan filtered in Python: the order is identical.
- Under a window function, `sym IN (...)` plans as "Cursor-order scan", which is grouped by
  symbol (descending) and in row order within each symbol. This only matters for queries that
  need time order across symbols. Mine add `ORDER BY sym, time` where the order is by symbol
  anyway (49, 50).
- QuestDB `ORDER BY` behaved as a stable sort in every test. `ORDER BY sym` on a 3.1M row
  quote subset kept table order for equal (sym, time) ties, and 60 equals a Python stable sort
  of 59's output. xdesc (14/15), `raze ... each asc distinct sym` (60) and `by` ordering all
  rely on this.
- `ASOF JOIN` keeps the left side's order and picks the LAST right row among right rows with
  equal timestamps (largest rowid), as kdb `aj` does. I tested this on quote/quote ties: both
  rows at 04:00:00.001112076 match seq 997. This holds with a keyed ON (sym), with a
  subquery on the right, and with an unkeyed join against a filtered subquery.
- `JOIN` (hash join) output follows the left (master) table order, so filtering against a
  grouped aggregate keeps time order (56, 59, 70).
- `UNION ALL` concatenates in order (57/58: maxbid block, then minask block).
- Window functions with `ORDER BY time` over the designated timestamp did not reorder ties.
  For 48, 49, 52, 54, 55, 61, 72, 74 and 75 I compared each result with a variant that has no
  window ORDER BY (pure scan order) and got identical output.

## Per query / group

### 1-9 raw filters
- `time<0D8` gives `time < '{date}T08:00:00'`. `within a b` gives `BETWEEN` on full timestamp
  literals (inclusive at both ends, as `within` is).
- 3: `time within 0D 1D` gives `BETWEEN '{date}T00:00:00' AND dateadd('d', 1, '{date}T00:00:00'::timestamp_ns)`.
  The dummy filters `0i<seq`, `0e<price` and `size<2147483647e` map literally. A null INT
  compares false in QuestDB, as in q, and seq has no nulls.
- `sym in list` gives `sym IN {list}`. `source = "N"` gives `source = 'N'`.

### 10-17 mid, column subsets
- `mid: (bid + ask) % 2` gives `(bid + ask)::double / 2`: the float32 sum, then double, as in q.
- 12/13: the nested `select from (select from quote ...)` kept as a subquery.
- 14/15: `` `mid xdesc `` gives `ORDER BY mid DESC, time`. The sort is stable, and rows tied
  on (mid, time) are identical in the two output columns anyway.

### 18-19
- `2000i<bsize+asize` gives `bsize + asize > 2000`.

### 20-23 liquidity-weighted mid
- `((bsize*bid)+asize*ask) % bsize+asize` (q evaluates right to left) gives
  `(bsize * bid + asize * ask)::double / (bsize + asize)`. The numerator stays FLOAT, as in q.
- `by 10 xbar time.minute, ex` gives `timestamp_floor('10m', time) minute ... GROUP BY minute, ex ORDER BY minute, ex`.
  The key column is named `minute`, as in q. Its value is a full timestamp, which the
  harness normalises to time of day.

### 24-29 pivots (.pvt.pivot)
- pivot.q: the last key column (ex or sym) becomes the columns, and the first value column
  (avgLiqWMid) fills them. Column names are the pivot values (`$string` of the char for ex, the
  symbol itself for sym), sorted ascending, and rows are sorted by minute.
- Mapping: `(SELECT minute, ex, liq FROM quote WHERE ...) PIVOT (avg(liq) FOR ex IN (SELECT DISTINCT ex FROM quote WHERE <same filter> ORDER BY ex) GROUP BY minute) ORDER BY minute`.
  The dynamic `IN (SELECT DISTINCT ...)` yields exactly the values present, as q does. A
  static IN list of all 50 parameter symbols would create columns for symbols with no
  quotes (iibh, for example).
  With a single unaliased aggregate, QuestDB names each column by the bare value
  (`A`, `ZION.P`), which matches q.
- 28/29 `fills` (forward fill down each column, leading nulls kept): the pivot columns are
  dynamic, so the fill runs in long form before pivoting. The CTE grid is
  (distinct minutes in the data) x (distinct syms), LEFT JOINed to the aggregates, then
  `last_value(v) IGNORE NULLS OVER (PARTITION BY sym ORDER BY minute ROWS UNBOUNDED PRECEDING)`,
  then PIVOT with `max(v)` (one row per cell). Verified: 28 equals a Python forward fill of 26,
  and 29 of 27.
  `SAMPLE BY ... FILL(PREV)` would also add minutes where no symbol had data, rows that q
  does not have.

### 30-33 avgSpread
- `avg(ask - bid)`. The subtraction is FLOAT, as in q, and avg is double.

### 34-43 wavg / dev / exnames
- `w wavg x` gives `weighted_avg(x, w)` (sum(w*x)/sum(w) in double).
- `dev` (population) gives `stddev_pop`. q `sdev` (sample) gives `stddev_samp`.
- `by exnames ex` gives a subquery `SELECT e.name ex, ... FROM quote q LEFT JOIN exnames e ON q.ex = e.ex`,
  then `GROUP BY ex ORDER BY ex`. The subquery avoids an alias clash between the output `ex`
  and `q.ex`.
- 39/40 are the same SQL as 37/38 (the q only differs by precomputing columns).

### 44 distinct in first-appearance order
- `select distinct` must keep input order, so `row_number() OVER ()` on the filtered scan
  gives the first-appearance index: `GROUP BY sym, ex` with `min(rn)`, then `ORDER BY` that.
  Bare `SELECT DISTINCT` has no order guarantee.

### 45-46
- `bsize wavg bid` gives `weighted_avg(bid, bsize)`.

### 47-55 moving and running windows
- `n mavg x` gives `avg(x) OVER (ORDER BY time ROWS BETWEEN n-1 PRECEDING AND CURRENT ROW)`.
  q mavg divides the null-skipping sum by the count of non-nulls, and QuestDB window avg
  skips nulls in the same way. I checked 49 per row in Python, including windows where every
  value is null.
- Aliasing the window result with the input column's name (`... price`, `... size`) works.
- `ungroup select ..., 5 mavg ... by sym` gives `PARTITION BY sym`, with `ORDER BY sym, time`.
- `sums x` gives `sum(x) OVER (ORDER BY time ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)`,
  column named `size` as q names it.
- 54 `update ... by sym from select ...`: two partitioned cumulative sums in a CTE, then
  `pv / sv`. The output stays in time order without ORDER BY (verified).

### 56, 59, 60, 70 fby filters
- `x = (agg;x) fby k` gives `t JOIN (SELECT k, agg(x) m FROM t GROUP BY k) ON keys WHERE t.x = m`.
  `fby ([] ex;sym)` uses a two-key join. Verified against Python brute force.
- 60 (`raze {...} peach exec asc distinct sym`) is the same row set as 59, ordered by sym
  and then table order, so `ORDER BY t.sym, t.time` (stable).

### 57/58 sequential where clauses with fby
- q where constraints are applied left to right, each on the rows that survived the previous
  one. So: rows for the sym, then rows with the max bid for their ex, then among THOSE the min
  time per ex (ties at that time all kept). This is a chain of CTEs with join filters, then
  `SELECT b1.*, 'maxbid' tag`, and the same for minask, then UNION ALL. Verified in Python.

### 61 prior
- `(<) prior seq` is seq[i] < seq[i-1]. The first item compares against null, which is false
  in q because null is the smallest value, and lag gives NULL, which also compares false.
  Mapped as `lag(seq) OVER (PARTITION BY sym ORDER BY time)` and `WHERE seq < p`.
  `ungroup` of a keyed table gives order sym, then time. Verified (13 rows).

### 62/63 time buckets
- `value[timeBuckets] bin time` and `timeBucketsStep time` (a step dictionary) both give
  `ASOF JOIN timeBuckets b` (no key) on the designated timestamps.
- 62 is ordered by ex, then bucket INDEX (q groups on the bin index before mapping it to a
  name), so it groups and orders by `b.bound` and drops it in an outer select. 63 groups by
  the name, so it orders alphabetically by `timeBucket`.
- `not corr=0h` gives `corr != 0`, applied in the left subquery before the join.

### 64/65 OHLC
- `SAMPLE BY 5m` with the designated timestamp aliased `time minute`, `first/last(price)`,
  wrapped and `ORDER BY sym, minute`. SAMPLE BY first/last follow table order.

### 66/67
- `SAMPLE BY 1m`, `first(asize)`, `first(bsize)`, then the outer `inbal` with an explicit
  double cast.

### 68/69 wsum / sdev / cor
- `w wsum x` gives `sum(w::double * x)`. `cor` gives `corr`. `sdev` gives `stddev_samp`.

### 71-75 sums differ (price runs)
- `differ price` gives `CASE WHEN rn = 1 OR price != lag(price) THEN 1 ELSE 0 END`, where
  rn = row_number marks the first row. A cumulative window sum then gives pricegroup.
  The window sum returns DOUBLE, so it is cast `::long` in a further CTE (q gives an
  integer).
- The aggregates `first price`, `FirstTime: first time` and `LastTime: last time` become
  `first(price)`, `min(time)` and `max(time)`. The data is time ordered, and min/max avoid
  any doubt about first/last over a CTE source. `cnt: count size` becomes `count()`, because
  q count includes nulls.
- 73-75 (`fby sym`) add `PARTITION BY sym` to every window. 75 filters `ex IN ('L','M')`
  before the windows, as q does.

### 76-78 med
- `med x` gives `percentile_cont(x::double, 0.5)`, which interpolates (2.5 for 1..4), as q
  med does. Keyed percentile_cont works.

### 79-84 aj
- `aj[`sym`time; t; q]` gives `(SELECT ... FROM trade WHERE ...) t ASOF JOIN (SELECT ... FROM quote) q ON (sym)`.
  Renamed quote columns (`quotecond`, `quoteex`) become select aliases. A trade with no prior
  quote gets NULL quote columns (q does the same).
- 81/82 `aj[`time; ...]` with both sides filtered to one sym: an unkeyed ASOF JOIN against a
  filtered quote subquery.
- 83 `` `sym`ex`time ``: `ON (sym, ex)`. Only the trade-side ex is output (it is a key).
- Verified 82 row by row against a bisect implementation (last quote with time <= trade time).

## Uncertainties (most likely sources of mismatch)

1. **float32 accumulation (sums/sum/wsum).** compareOutput.q uses an ABSOLUTE 5e-5 threshold.
   - `sums size` (51-55): q `+\` over reals accumulates sequentially in float32. QuestDB window
     `sum(float)` accumulates in DOUBLE. For ZSL (52) the gap between sequential float32 and
     double cumsums reaches 0.34, and SQL has no way to emulate sequential float32 cumsum.
     51 and 53 are small and integer-valued, so probably exact; 52 and 55 are at risk. 54's
     ratio should be within tolerance.
   - Aggregate `sum size` (62-65, 71-75): QuestDB `sum(float)` accumulates in float32 in table
     order. In one test it gave 19320.822 against the exact 19320.82087. I left it native,
     assuming kdb accumulates reals in float32 too. If kdb accumulates in double, these differ
     in the 3rd or 4th decimal wherever sizes are fractional. Parallel GROUP BY can also change
     the summation order.
   - `wsum` (68/69): values about 5e9. I used double products and a double sum. If kdb uses
     real products, or a different summation order, an absolute 5e-5 comparison fails whatever
     the method, unless the algorithm matches exactly.
2. **`exnames` null group**: assumed to be a null symbol sorting first (q `asc`). The data
   has G, H and U exchanges missing from exnames.
3. **Pivot column naming** for ex (char) values: assumed `$string c`, so a single-letter
   column name.
4. **57/58**: assumed the q where clause is sequential (the documented q semantics). If it
   were evaluated in parallel, the result set would differ.
5. **62**: ordered by bucket bound, not by name (q groups on the integer bin index). The
   `sortby` metadata says `ex,timeBucketIdx`, which agrees.
6. **44**: one row in this dataset, so the order logic was not exercised beyond executing.

## QuestDB errors and surprises hit
- `time IN (SELECT ...)` on a TIMESTAMP gives "cannot compare TIMESTAMP with type CURSOR".
  Use a JOIN instead (as the skill says).
- The `sym IN (...)` plan changes under window functions (Cursor-order scan, grouped by
  symbol). A row-order check wrapped in `lag() OVER ()` around a plain IN query falsely
  reported out-of-order rows. Check order on the direct query output instead.
- Window `sum` over FLOAT returns DOUBLE, while GROUP BY `sum` over FLOAT returns FLOAT
  (accumulated in float32). Window sum of an INT CASE expression returns DOUBLE, so cast it
  to long for integer keys.
- PIVOT `FOR col IN (SELECT DISTINCT ...)` works and makes the columns match the data. Column
  names containing dots (`ZION.P`) are accepted.
- `dateadd('d', 1, '<date>T00:00:00'::timestamp_ns)` works in a BETWEEN bound against a
  TIMESTAMP_NS column.
