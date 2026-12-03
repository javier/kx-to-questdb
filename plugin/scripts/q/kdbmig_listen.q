/ kdbmig_listen.q: record the queries and connections a kdb+ process receives,
/ for a kdb+ to QuestDB migration. Written by the kdb-to-questdb plugin
/ (Apache 2.0); read it before loading it.
/ .
/ It changes this process's message handlers (.z.pg .z.ps .z.po .z.pc) until
/ .kdbmig.stop[] restores them, and adds a little work to every message. Load it
/ only where the owner has agreed: a replica, a test gateway, a chained
/ tickerplant; not a process on the critical path.
/ .
/ q)\l kdbmig_listen.q
/ q).kdbmig.listen "/path/to/kdbmig_listen.log"
/ (let the usual workload run: a full business day covers most queries)
/ q).kdbmig.stop[]
/ On a process started with -u, which blocks file access outside the working
/ directory for remote handles (q/basics/cmdline), put the log inside it.
/ .
/ Each line of the log is a JSON object:
/   ts  UTC timestamp (.z.p)            ev   pg sync, ps async, po open, pc close
/   w   client handle (.z.w)            u    user (.z.u)
/   a   client IPv4 address (.z.a)      ms   time to evaluate (pg, ps)
/   q   the message: a string as sent (up to .kdbmig.MAXQ characters); a
/       function call as name[arg;...], each large argument summarised as
/       <type count>, so data that feeds publish is never written
/   err the error signalled, if any; it is signalled to the client as before
/ .
/ q used, from code.kx.com/q: .z.pg .z.ps .z.po .z.pc .z.a .z.u .z.w .z.p
/ (q/ref/dotz); saving and restoring handlers as q/kb/using-dotz describes;
/ hopen and appending text to a file handle (q/ref/hopen); .j.j; .Q.s1;
/ sublist; vs; get; set; . and @ (Apply and Trap); \x (restore a default handler).

.kdbmig.MAXQ:4000;
.kdbmig.lh:0Ni;

.kdbmig.ip:{"." sv string "i"$0x0 vs x};

/ one argument of a function call: small values as q text, large ones summarised
.kdbmig.arg:{$[(type x) within -19 -1h; .Q.s1 x;
  (10h=type x) and 200>count x; .Q.s1 x;
  ((type x) within 1 19h) and 20>count x; .Q.s1 x;
  "<",string[type x]," ",string[count x],">"]};

.kdbmig.text:{$[10h=type x; .kdbmig.MAXQ sublist x;
  (0h=type x) and 0<count x;
    [f:first x; nm:$[-11h=type f; string f; 100h=type f; .kdbmig.MAXQ sublist .Q.s1 f; .kdbmig.arg f];
     nm,"[",(";" sv .kdbmig.arg each 1_x),"]"];
  .kdbmig.arg x]};

.kdbmig.write:{[ev;w;q;ms;err]
  d:`ts`ev`w`u`a`q`ms`err!(.z.p;ev;w;.z.u;.kdbmig.ip .z.a;q;ms;err);
  .kdbmig.lh (.j.j d),"\n";}

/ a message handler: run the original, log, and signal its error unchanged
.kdbmig.wrap:{[ev;orig;x]
  t0:.z.p;
  r:.[{(0b;x y)};(orig;x);{(1b;x)}];
  .[.kdbmig.write;(ev;.z.w;.kdbmig.text x;1e-6*"j"$.z.p-t0;$[r 0;r 1;""]);{}];
  if[r 0; 'r 1];
  r 1}

.kdbmig.conn:{[ev;orig;h] .[.kdbmig.write;(ev;h;"";0n;"");{}]; orig h}

.kdbmig.listen:{[path]
  if[not null .kdbmig.lh; '"kdbmig: already listening; .kdbmig.stop[] first"];
  ks:`pg`ps`po`pc;
  .kdbmig.had:ks!{@[{get x;1b};x;0b]} each `.z.pg`.z.ps`.z.po`.z.pc;
  .kdbmig.orig:ks!(@[get;`.z.pg;{[e] value}]; @[get;`.z.ps;{[e] value}];
    @[get;`.z.po;{[e] {[h]}}]; @[get;`.z.pc;{[e] {[h]}}]);
  .kdbmig.lh:hopen hsym `$path;
  .[.kdbmig.write;(`start;0Ni;"";0n;"");{}];
  .z.pg:.kdbmig.wrap[`pg;.kdbmig.orig`pg];
  .z.ps:.kdbmig.wrap[`ps;.kdbmig.orig`ps];
  .z.po:.kdbmig.conn[`po;.kdbmig.orig`po];
  .z.pc:.kdbmig.conn[`pc;.kdbmig.orig`pc];
  -1 "kdbmig: listening, writing to ",path,"; .kdbmig.stop[] restores the handlers";}

.kdbmig.stop:{
  if[null .kdbmig.lh; '"kdbmig: not listening"];
  / -U disables \x (q/basics/cmdline): then set the documented default instead
  / (value for .z.pg and .z.ps, q/ref/dotz; a no-op for .z.po and .z.pc)
  {[k] $[.kdbmig.had k; (`$".z.",string k) set .kdbmig.orig k;
    @[system;"x .z.",string k;{[k;e] (`$".z.",string k) set .kdbmig.orig k}[k]]]} each key .kdbmig.had;
  .[.kdbmig.write;(`stop;0Ni;"";0n;"");{}];
  hclose .kdbmig.lh;
  .kdbmig.lh:0Ni;
  -1 "kdbmig: stopped, handlers restored";}
