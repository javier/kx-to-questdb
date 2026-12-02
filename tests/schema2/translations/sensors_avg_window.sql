-- t is a q timespan kept as LONG nanoseconds. within is inclusive at both
-- ends: -0D01:00 = -3600e9 ns, 2D00:00 = 172800e9 ns. `avg reading` keeps
-- the name reading. Keyed result sorted by unit (byte order: C, F, bar).
SELECT unit,
       avg(reading) AS reading,
       count() AS n
FROM sensors
WHERE t BETWEEN -3600000000000L AND 172800000000000L
GROUP BY unit
ORDER BY unit
