# Held-out translations (with kdb-to-questdb skill): notes

All 21 queries translated, none skipped. Every translation ran against the
QuestDB 10.2 instance with freqInstr=ZSL, infreqInstr=ZJK and the tiny
parameter lists. Output file: `translations/heldout-skill.psv`.

## Per query

1. `select last price, last time by sym from trade`. `GROUP BY sym ORDER BY
   sym` with `last(price) price, last(time) time`. q names `last x` after `x`.
   `last()` in GROUP BY follows table order. All trade syms are uppercase, so
   ASCII vs other collation does not matter here.
2. `size wavg price`. `weighted_avg(price::double, size::double)`, argument
   order swapped as the skill says; `count i` becomes `count()`. Checked equal
   to `sum(size*price)/sum(size)` in double. Doubt: whether q computes `wavg`
   on reals in float32; differences would be below tolerance anyway.
3. Plain filter, `SELECT *`. 291 rows in time order.
4. `select[5]` is `LIMIT 5`.
5. `select[-5]` is `LIMIT -5`: QuestDB returns the last five in ascending
   table order, checked against a `row_number() ... ORDER BY rn DESC` probe.
6. `5 # \`size xdesc`. `ORDER BY size DESC` with a `row_number() OVER ()`
   tie breaker so ties stay in table order (q `xdesc` is stable), then the
   explicit column list to drop `rn`. The top five are all ties at 1458594,
   so the tie breaker matters.
7. `5 xbar time.minute`. `timestamp_floor('5m', time) minute`, `GROUP BY
   minute ORDER BY minute`, as in the skill. `first`/`last` for open/close.
8. `avg ask - bid` with `bid > 0e, ask > bid`. `avg(ask - bid)`: the
   subtraction stays FLOAT like q's real arithmetic, then avg is DOUBLE.
   Subtracting in double instead differs by about 1e-8 relative, inside
   tolerance either way.
9. `deltas price`. `coalesce(price - lag(price) OVER (ORDER BY time),
   price)`: the first item is the price itself. ZJK has no null prices, so
   coalesce is safe here; a `row_number() = 1` CASE would be the strict form.
10. `10 mmax`, `10 mmin`. `max/min(price) OVER (ORDER BY time ROWS BETWEEN 9
    PRECEDING AND CURRENT ROW)`; q's moving windows include the current row
    and shrink at the start, as ROWS frames do.
11. `ema[0.1; price]`. Native `avg(price, 'alpha', 0.1) OVER (ORDER BY
    time)`. Checked by hand: it seeds with the first price and applies
    e = 0.9 e + 0.1 x, which is q's `ema` definition.
12. `count i by ex` with `time within 0D09:30 0D16:00`. `BETWEEN` on the
    full timestamps (inclusive like `within`), `GROUP BY ex ORDER BY ex`.
13. `count distinct sym` where `ex = "P"`. `count_distinct(sym) n`, one row.
14. `lj \`sym xkey master`. `LEFT JOIN master m ON t.sym = m.sym` over the
    filtered trades, projecting `roundLot` and `description`. master has one
    row per sym (87 rows, 87 distinct). Verified the join output keeps the
    left side's table order on all 324139 rows by carrying a row number
    through it.
15. `wj` with window `-0D00:00:02 0D00:00:00`, `max ask`, `min bid`. QuestDB
    `WINDOW JOIN quote q ON (t.sym = q.sym) RANGE BETWEEN 2 seconds PRECEDING
    AND 0 seconds PRECEDING INCLUDE PREVAILING`, left filter on the symbol
    and regular hours. Verified against a Python reimplementation of q `wj`
    semantics (quotes from `bin` of the window start to `bin` of the end, so
    the prevailing quote is included): 121 of 121 rows match exactly. Doubt:
    q's `bin start` excludes earlier quotes that share the exact start
    timestamp and QuestDB's prevailing rule may differ there; with ns stamps
    no such case occurs in this data. Also q returns -0w/0w for an empty
    window where QuestDB returns null; not triggered here.
16. `sym like "ZB*"`. `sym LIKE 'ZB%'` (case sensitive, as in q).
17. `avg price by sym, ex` with `ex in "PQ"`. `ex IN ('P', 'Q')`, `GROUP BY
    sym, ex ORDER BY sym, ex`.
18. Plain filter `bid > ask`, projected columns.
19. `cnt: count i, vol: sum size by sym, 30 xbar time.second`.
    `timestamp_floor('30s', time) second`, `sum(size::double)` per the
    skill's real-sum rule (sizes are fractional here), ordered by sym, second.
20. `first time, last time, n: count i by sym`. q renames the duplicate
    column, giving `time` and `time1`. Doubt: this relies on q's duplicate
    column naming rule (`time1`); if the reference names it differently the
    column set will not match.
21. `size = (max; size) fby sym, ex = "P"`. Join to `max(size)` per sym over
    the whole table (the fby is evaluated before the `ex` filter, as q
    applies where clauses left to right), then `WHERE t.size = m.mx AND t.ex
    = 'P'`. 37 rows, time ordered (hash join keeps left order).

## Where the skill helped

- `wavg` argument swap (`weighted_avg(x, w)`), `count i` as `count()`.
- `xbar time.minute` as `timestamp_floor` with the q key name kept, and
  `GROUP BY ... ORDER BY key` for keyed results.
- `sum` on reals cast to double.
- `within` as inclusive `BETWEEN` on full timestamps.
- `fby` as a join to a grouped subquery, hash join keeping left order, and
  the left-to-right where clause rule.
- Plain selects need no ORDER BY because rows come back in time order.
- `mavg` frame pattern carried over directly to `mmax`/`mmin`.

## Where the skill was silent

- `select[n]` / `select[-n]` (LIMIT and negative LIMIT).
- `n # xdesc` with stable ties: the skill says "QuestDB ORDER BY is stable
  on the tested data" but gives no deterministic tie breaker; I used
  `row_number() OVER ()`.
- `mmax`/`mmin`, `deltas` (only `(<) prior` and `differ` are covered;
  `deltas` needs the first-item-is-itself rule), `ema` (native
  `avg(x, 'alpha', a)` was in the questdb skill, not this one).
- `wj`/`wj1` and how they map to `WINDOW JOIN ... INCLUDE/EXCLUDE
  PREVAILING`, including the boundary and empty-window differences.
- `lj` with a keyed table (only `aj` is listed).
- `count distinct` as `count_distinct`.
- `like` patterns (`*` to `%`, `?` to `_`).
- q's duplicate column renaming (`time`, `time1`) in select results; the
  general q result naming rules are not written down beyond "keep the key
  name".

## Where the skill was wrong or misleading

- Nothing found wrong. One mild point: the skill's `deltas` row groups it
  with `(<) prior` and `differ` and says "the first row compares against
  null", which is true for `prior` but not for `deltas`, whose first item is
  the value itself (q: `deltas x` is `x - prev x` with the first item kept).
  Following that row literally would yield null for the first delta.
