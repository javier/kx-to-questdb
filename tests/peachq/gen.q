/ A small kdb+ estate for the plugin's tests, written for PeachQ (an MIT q
/ implementation) and plain q alike: a date-partitioned HDB with a sym file,
/ reference tables and the entitlements an access handler reads.
/ q gen.q DIR
/ Deterministic: the same DIR content on every run.

db:hsym `$first .z.x;
syms:`AAPL`IBM`MSFT`NVDA`ORCL;
dates:2026.07.01 2026.07.02 2026.07.03;
n:2000;

/ one day of trades: n rows, time of day spread from 09:30, sorted by sym then time
mk:{[d;k]
  s:syms k mod count syms;
  t:09:30:00.000000000+`timespan$1000000000*k;
  p:100+(k mod 97)%10;
  z:100*1+k mod 17;
  c:"ABCD" k mod 4;
  `sym`time xasc ([]sym:s;time:t;price:p;size:z;cond:c)}

/ quotes: three per trade slot, bid below ask
mq:{[d;k]
  s:syms k mod count syms;
  t:09:30:00.000000000+`timespan$333333333*k;
  b:100+(k mod 89)%10;
  `sym`time xasc ([]sym:s;time:t;bid:b;ask:b+0.01*1+k mod 3;bsize:100*1+k mod 7;asize:100*1+k mod 5)}

{[d] `pq_trade set mk[d;til n]; .Q.dpft[db;d;`sym;`pq_trade]}each dates;
{[d] `pq_quote set mq[d;til 3*n]; .Q.dpft[db;d;`sym;`pq_quote]}each dates;

/ reference tables: one keyed by sym, and accounts with keyword column names (user, limit)
pq_instr:([sym:syms] name:("Apple";"IBM";"Microsoft";"Nvidia";"Oracle"); lot:100 100 100 50 100);
(` sv db,`pq_instr) set pq_instr;
pq_accounts:([] user:`admin`alice`bob; desk:`ops`eq`eq; limit:0 1000000 500000);
(` sv db,`pq_accounts) set pq_accounts;

/ entitlements: which syms each user may read
pq_ent:([] user:`alice`alice`bob`bob; sym:`AAPL`MSFT`IBM`ORCL);
(` sv db,`pq_ent) set pq_ent;

-1 "estate: ",string[count dates]," dates of pq_trade, ",string[n]," rows each, in ",1_string db;
exit 0
