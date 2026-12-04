/ kdbmig_listen.q: record the queries and connections a kdb+ process receives,
/ for a kdb+ to QuestDB migration. Written by the kdb-to-questdb plugin
/ (Apache 2.0); read it before loading it.
/ .
/ It changes this process's message handlers (.z.pg .z.ps .z.po .z.pc) until
/ .kdbmig.stop[] restores them, and adds a little work to every message. Load it
/ only where the owner has agreed: a replica, a test gateway, a chained
/ tickerplant; not a process on the critical path. On a tickerplant, prefer
/ not to: every feed message would be logged.
/ .
/ The plugin loads, starts and stops it over IPC (capture.py listen). By hand:
/ q)\l kdbmig_listen.q
/ q).kdbmig.listenFor["/path/to/kdbmig_listen.log"; 600]   / stops itself after 600 s
/ q).kdbmig.listen "/path/to/kdbmig_listen.log"             / until .kdbmig.stop[]
/ q).kdbmig.stop[]
/ The deadline is checked on each message, so the handlers come back at the
/ first message after it, without a timer (the process may use .z.ts itself).
/ On a process started with -u, which blocks file access outside the working
/ directory for remote handles (q/basics/cmdline), put the log inside it.
/ .
/ .kdbmig.stop[] gives back exactly what was there: a handler the process had
/ is set to its original again; one it did not have is deleted from .z, so
/ q's default applies as before (no placeholder is left behind).
/ .kdbmig.check[] says, per handler, whether that holds.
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
/ sublist; vs; get (trapped, to test whether a handler is defined); set;
/ key of a namespace (q/ref/key); functional delete of
/ a name from a namespace (q/basics/funsql, q/ref/delete); . and @ (Apply and Trap).

.kdbmig.MAXQ:4000;
if[not `lh in key `.kdbmig; .kdbmig.lh:0Ni];   / reloading the script keeps a running listener
.kdbmig.until:0Np;
.kdbmig.n:0;
.kdbmig.path:"";
.kdbmig.H:`pg`ps`po`pc;
/ is .z.<k> defined? Read it and trap the error, rather than look in key `.z:
/ not every q lists handlers there, and a handler wrongly thought absent
/ would be deleted on stop instead of restored
.kdbmig.isset:{[k] @[{get x; 1b}; `$".z.",string k; 0b]};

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
  .kdbmig.lh (.j.j d),"\n";
  .kdbmig.n+:1;}

/ past the deadline: stop at the first message after it
.kdbmig.due:{if[(not null .kdbmig.until) and .z.p>.kdbmig.until; @[.kdbmig.stop;::;{}]];}

/ a message handler: run the original, log, and signal its error unchanged
.kdbmig.wrap:{[ev;orig;x]
  t0:.z.p;
  r:.[{(0b;x y)};(orig;x);{(1b;x)}];
  .[.kdbmig.write;(ev;.z.w;.kdbmig.text x;1e-6*"j"$.z.p-t0;$[r 0;r 1;""]);{}];
  .kdbmig.due[];
  if[r 0; 'r 1];
  r 1}

.kdbmig.conn:{[ev;orig;h] .[.kdbmig.write;(ev;h;"";0n;"");{}]; .kdbmig.due[]; orig h}

.kdbmig.listen:{[path]
  if[not null .kdbmig.lh; '"kdbmig: already listening; .kdbmig.stop[] first"];
  ks:.kdbmig.H;
  .kdbmig.had:ks!.kdbmig.isset each ks;
  .kdbmig.orig:ks!(@[get;`.z.pg;{[e] value}]; @[get;`.z.ps;{[e] value}];
    @[get;`.z.po;{[e] {[h]}}]; @[get;`.z.pc;{[e] {[h]}}]);
  .kdbmig.lh:hopen hsym `$path;
  .kdbmig.path:path;
  .kdbmig.n:0;
  .[.kdbmig.write;(`start;0Ni;"";0n;"");{}];
  .z.pg:.kdbmig.wrap[`pg;.kdbmig.orig`pg];
  .z.ps:.kdbmig.wrap[`ps;.kdbmig.orig`ps];
  .z.po:.kdbmig.conn[`po;.kdbmig.orig`po];
  .z.pc:.kdbmig.conn[`pc;.kdbmig.orig`pc];
  -1 "kdbmig: listening, writing to ",path,"; .kdbmig.stop[] restores the handlers";
  .kdbmig.status[]}

.kdbmig.listenFor:{[path;secs]
  r:.kdbmig.listen path;
  .kdbmig.until:.z.p+"n"$1e9*secs;
  .kdbmig.status[]}

.kdbmig.stop:{
  if[null .kdbmig.lh; '"kdbmig: not listening"];
  / handlers the process had get their originals back; the ones added here are
  / deleted from .z, which leaves q's default as before
  {[k] $[.kdbmig.had k; (`$".z.",string k) set .kdbmig.orig k; ![`.z;();0b;enlist k]]} each .kdbmig.H;
  .[.kdbmig.write;(`stop;0Ni;"";0n;"");{}];
  hclose .kdbmig.lh;
  .kdbmig.lh:0Ni;
  .kdbmig.until:0Np;
  -1 "kdbmig: stopped, handlers restored";
  .kdbmig.check[]}

/ per handler: is it what it was before .kdbmig.listen (the original, or absent)?
.kdbmig.check:{.kdbmig.H!{[k] $[.kdbmig.had k; .kdbmig.orig[k]~get `$".z.",string k; not .kdbmig.isset k]} each .kdbmig.H}

.kdbmig.status:{`listening`log`until`lines!(not null .kdbmig.lh; .kdbmig.path; .kdbmig.until; .kdbmig.n)}
