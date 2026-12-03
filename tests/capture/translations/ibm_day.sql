-- table order within one sym of a p#sym partition is time order
SELECT time, price, size, qty, lot, flag, cond
FROM cap_trade
WHERE time IN '2026-07-02' AND sym = 'IBM'
