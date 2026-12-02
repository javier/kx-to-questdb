-- time<0D08:00:02 is a time-of-day bound applied to each partition date.
-- Parted HDB order: date, then sym, then time (ORDER BY is stable, ties keep load order).
SELECT CAST(timestamp_floor('d', time) AS DATE) AS date, time, sym, bid
FROM fx
WHERE time IN '2026-07-[01..02]'
  AND time < dateadd('s', 28802, timestamp_floor('d', time))
ORDER BY date, sym, time
