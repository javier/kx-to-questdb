-- month=2026.07m filters the HDB partition: exchTime and recvTime always fall
-- in the same month, so a TICK on the designated timestamp selects it.
-- recvTime.date=2026.07.02 becomes a TICK on recvTime.
-- first each on an empty list is a null float in q; bidPx[1] on an empty
-- array is NULL. count each is the array length (0 for empty).
-- The HDB stores rows in receive order, so q's table order is recvTime order
-- (recvTime is unique).
SELECT recvTime, exchTime,
       bidPx[1] AS bestBid,
       askPx[1] AS bestAsk,
       dim_length(bidPx, 1)::long AS depth
FROM book
WHERE instrument = 'ETH-USD-PERP'
  AND exchTime IN '2026-07'
  AND recvTime IN '2026-07-02'
ORDER BY recvTime
