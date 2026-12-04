/ The estate's tickerplant: q tp.q -p PORT
/ A minimal tickerplant following the protocol KX documents
/ (code.kx.com/q/architecture/tickq, uq): .u.sub[t;syms] returns
/ (t; empty schema) and registers the caller; each batch is published as
/ an async upd[t;data]; .u.end[d] is sent at end of day. It also keeps the
/ day's rows, as an RDB does, so a subscriber can catch up with a select.
/ Ticks are deterministic: batch k of the day is the same on every run.
/ .u.pause[] and .u.go[] stop and start publishing; .u.eod[] ends the day.

.u.d:2026.07.04;                       / the day after the HDB's last date
pq_trade:([]time:`timespan$();sym:`symbol$();price:`float$();size:`long$();cond:`char$());
pq_quote:([]time:`timespan$();sym:`symbol$();bid:`float$();ask:`float$();bsize:`long$();asize:`long$());
.u.t:`pq_trade`pq_quote;
.u.w:.u.t!(();());
.u.k:0;
.u.syms:`AAPL`IBM`MSFT`NVDA`ORCL;

.u.sub:{[t;s]
  if[not t in .u.t; '"no such table: ",string t];
  .u.w[t],:enlist (.z.w;s);
  (t;0#value t)};

.u.pub:{[t;x] {[t;x;h] neg[h] (`upd;t;x)}[t;x] each distinct .u.w[t][;0]};

.z.pc:{[h] .u.w:{[h;x] x where not h=x[;0]}[h] each .u.w};

/ batch k: 3 trades and 6 quotes, 100 ms apart from 09:30
.u.batch:{[k]
  t:09:30:00.000000000+`timespan$100000000*k;
  i:k+til 3;
  tr:([]time:3#t;sym:.u.syms i mod 5;price:100+(i mod 50)%10;size:100*1+i mod 9;cond:"ABC" i mod 3);
  j:k+til 6;
  qu:([]time:6#t;sym:.u.syms j mod 5;bid:100+(j mod 40)%10;ask:100.05+(j mod 40)%10;bsize:100*1+j mod 4;asize:100*1+j mod 6);
  (tr;qu)};

.u.tick:{
  b:.u.batch .u.k;
  `pq_trade insert b 0; `pq_quote insert b 1;
  .u.pub[`pq_trade;b 0]; .u.pub[`pq_quote;b 1];
  .u.k+:1};

.u.pause:{system "t 0"};
.u.go:{system "t 100"};
.u.eod:{
  d:.u.d;
  {[d;h] neg[h] (`.u.end;d)}[d] each distinct raze {x[;0]} each value .u.w;
  .u.d+:1; .u.k:0;
  delete from `pq_trade; delete from `pq_quote;
  d};

.z.ts:{.u.tick[]};
.u.go[];
-1 "tickerplant ready, day ",string .u.d;
