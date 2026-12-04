/ The estate's HDB process: q hdb.q DIR -p PORT -U USERFILE
/ An access handler like many production HDBs have: admins run any q;
/ traders call .api functions only, as a list ((`.api.f;args...)), and see
/ only the syms they are entitled to.

system "l ",first .z.x;

.perm.role:`admin`alice`bob!`admin`trader`trader;
.perm.syms:{[u] $[`admin=.perm.role u; exec sym from pq_instr; exec sym from pq_ent where user=u]};

/ the caller's syms among s (` for all of them)
.util.allowed:{[s] $[s~`; .perm.syms .z.u; ((),s) inter .perm.syms .z.u]};

.api.trades:{[d;s] select from pq_trade where date=d, sym in .util.allowed s};
.api.daily:{[d] select n:count i, vol:sum size, vwap:size wavg price by sym from pq_trade where date=d, sym in .util.allowed`};
.api.last:{[d] select last time, last price by sym from pq_trade where date=d, sym in .util.allowed`};
.risk.limits:{[] select from pq_accounts};

.z.pg:{[x]
  r:.perm.role .z.u;
  if[null r; '"access denied"];
  if[r=`admin; :value x];
  if[10h=type x; '"use the .api functions"];
  f:first x;
  if[not -11h=type f; '"use the .api functions"];
  if[not f like ".api.*"; '"not permitted: ",string f];
  value x};

-1 "hdb ready";
