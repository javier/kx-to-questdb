-- time<0D08:00:02 is a time-of-day bound applied to each partition date: one TICK
-- interval per date, half-open like q's < (a row at exactly 08:00:02 is excluded).
-- Parted HDB order: date, then sym, then time (ORDER BY is stable, ties keep load order).
SELECT CAST(timestamp_floor('d', time) AS DATE) AS date, time, sym, bid
FROM fx
WHERE time IN '2026-07-[01..02]T00:00;8h2s'
ORDER BY date, sym, time
