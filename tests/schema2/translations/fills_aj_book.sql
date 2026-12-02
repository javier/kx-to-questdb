-- aj[`instrument`time] -> ASOF JOIN ON (instrument), keeping the left (first
-- 400 fills in ts order) row order. `time xasc` on book is exactly QuestDB's
-- designated timestamp order; exchTime has no ties within an instrument, so
-- the tie-break among equal times does not arise.
-- first each on an empty book side (or no prevailing row) is a null float;
-- array[1] gives NULL in both cases.
WITH f AS (
  SELECT instrument, ts AS time, price FROM executions LIMIT 400
),
b AS (
  SELECT instrument, exchTime AS time, bidPx, askPx FROM book
)
SELECT f.instrument, f.time, f.price,
       b.bidPx[1] AS bid,
       b.askPx[1] AS ask
FROM f ASOF JOIN b ON (instrument)
