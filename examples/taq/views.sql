-- RDB-side state for the TAQ replay, as materialized views over the live tables.
CREATE MATERIALIZED VIEW {prefix}bars_1m AS (
  SELECT time, sym, first(price) AS open, max(price) AS high, min(price) AS low,
         last(price) AS close, sum(size::double) AS volume, count() AS trades
  FROM {prefix}trade SAMPLE BY 1m
) PARTITION BY DAY;
CREATE MATERIALIZED VIEW {prefix}last_quote AS (
  SELECT time, sym, bid, ask, bsize, asize, ex FROM {prefix}quote
) EXPIRE ROWS KEEP LATEST ON time PARTITION BY sym;
