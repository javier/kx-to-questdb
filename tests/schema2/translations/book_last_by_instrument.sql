-- `select by instrument` with no aggregate keeps the last row per key in table
-- order. The HDB stores rows in receive order (recvTime is unique and matches
-- `index` order), so "last" is the latest recvTime, not the latest exchTime
-- (the designated timestamp). q sorts the keyed result by instrument.
-- idiom: not LATEST ON, which requires the designated timestamp (exchTime).
-- `month` is the HDB virtual partition column: first day of the month of the
-- row (exchTime and recvTime fall in the same month for every row).
WITH r AS (
  SELECT instrument,
         CAST(timestamp_floor('M', recvTime) AS DATE) AS month,
         index, exchTime, recvTime, venue,
         row_number() OVER (PARTITION BY instrument ORDER BY recvTime DESC) AS rn
  FROM book
)
SELECT instrument, month, index, exchTime, recvTime, venue
FROM r
WHERE rn = 1
ORDER BY instrument
