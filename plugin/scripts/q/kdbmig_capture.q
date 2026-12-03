/ kdbmig_capture.q: collect what a kdb+ to QuestDB migration needs, on the
/ kdb+ host, in one command. Written by the kdb-to-questdb plugin
/ (Apache 2.0); read it before running it. It only reads: no table, variable
/ or setting of the database is changed.
/ .
/ Over an HDB directory:
/   q kdbmig_capture.q -db /path/to/hdb -out /path/to/capture [-queries queries.jsonl] [-noexport] [-tables a,b]
/ Rerun the same command after an interruption: parts already written are
/ kept. To export in parallel, run one process per group of tables (-tables).
/ Inside a running process (a gateway whose functions the queries call):
/   q)\l kdbmig_capture.q
/   q).kdbmig.run `out`queries!("/path/to/capture";"queries.jsonl")
/ .
/ Writes under -out:
/   meta/<table>.csv          0!meta of every table
/   functions/<name>.q        source of every q function (root and user namespaces)
/   inventory.json            tables, partitions, row counts, function names
/   export/<table>/<partition>/<table>.csv   partitioned tables, one file per partition
/   export/<table>.csv        other tables
/   reference/<id>.csv        result of each query in -queries (JSON lines with id and q)
/   permissions/              user names of the -u/-U file (no passwords) and
/                             the source of custom .z handlers
/ Copy the -out directory to the migration host and continue with the plugin.
/ .
/ q used, from code.kx.com/q: \P (precision), .Q.opt, tables, meta, .Q.qp,
/ .Q.pf, .Q.pv, .Q.cn, \f, key (of a namespace; of a file symbol, empty when
/ the file does not exist), inter, vs, get, value (a lambda's source is its last
/ item), .Q.s1, .Q.qt, functional select ?[t;c;b;a], #, csv 0: (Prepare Text)
/ and 0: (Save Text, which creates missing directories), read0, .j.k, .j.j,
/ @ (Trap At).

\P 0

.kdbmig.file:{[dir;f] hsym `$dir,"/",f};

/ nested columns become text: numbers separated by spaces, symbols in q form
/ simple vectors (types 1-19) stay; general lists (0) and on-disk nested
/ columns (77+t, "mapped list of lists", q/basics/datatypes) become text
.kdbmig.col:{$[(type x) within 1 19h; x;
  (type x) within 20 76h; value x;  / enumeration: value gives its symbols (q/ref/value)
  0=count x; x;
  10h=type first x; {(),x} each x;
  11h=type first x; {"",raze "`",'string x} each x;
  {$[count x; " " sv string x; ""]} each x]};
.kdbmig.flat:{[t] t:0!t; c:cols t; flip c!.kdbmig.col each t c};
.kdbmig.csv:{[dir;f;t] .kdbmig.file[dir;f] 0: csv 0: .kdbmig.flat t};

.kdbmig.parted:{x where {1b~@[.Q.qp;value x;0b]} each x};
.kdbmig.fnames:{
  / single-letter namespaces are reserved for KX (code.kx.com/q/ref/dotq)
  ns:{x where 1<count each string x} (key `) except `kdbmig;
  (system "f"),raze {`$(".",string[x],"."),/:string system "f .",string x} each ns};
.kdbmig.src:{f:get x; $[100h=type f; last value f; .Q.s1 f]};
.kdbmig.fname:{s:string x; $["."=first s; 1_s; s]};
.kdbmig.pstr:{s:string x; $["m"=last s; -1_s; s]};

/ meta reads only the first item of each column (q/ref/meta), and a partitioned
/ table's schema comes from its latest partition (q/ref/dotq .Q.bv): when that
/ partition is empty, list columns have no type. Take meta from the first
/ partition with rows instead.
.kdbmig.tmeta:{[pt;t] $[t in pt;
  [k:.Q.cn value t; $[any k>0; meta ?[t;enlist(=;.Q.pf;.Q.pv first where k>0);0b;()]; meta t]];
  meta t]};

.kdbmig.meta:{[out]
  ts:tables[];
  pt:.kdbmig.parted ts;
  {[out;pt;t] .kdbmig.csv[out;"meta/",string[t],".csv";0!.kdbmig.tmeta[pt;t]]}[out;pt] each ts;
  rows:{[pt;t] $[t in pt; sum .Q.cn value t; count value t]}[pt] each ts;
  fs:.kdbmig.fnames[];
  {[out;n] .kdbmig.file[out;"functions/",.kdbmig.fname[n],".q"] 0: enlist string[n],":",.kdbmig.src n}[out] each fs;
  info:`tables`partitioned`rows`functions!(ts;pt;rows;fs);
  if[count pt; info[`partition_field`partitions]:(.Q.pf;.kdbmig.pstr each .Q.pv)];
  .kdbmig.file[out;"inventory.json"] 0: enlist .j.j info;
  -1 "meta: ",string[count ts]," tables, ",string[count fs]," functions";}

/ a part (a partition, or a whole table) is done once its CSV is written:
/ its <table>.done marker is written last, so a rerun skips it (key of a
/ file symbol is empty when the file does not exist, q/ref/key)
.kdbmig.done:{[out;f] not () ~ key .kdbmig.file[out;f]};

.kdbmig.export:{[out;only]
  ts:tables[]; if[count only; ts:ts inter only]; pt:.kdbmig.parted ts;
  {[out;t]
    {[out;t;p]
      d:"export/",string[t],"/",.kdbmig.pstr[p],"/",string t;
      if[.kdbmig.done[out;d,".done"]; -1 "export ",string[t]," ",string[p],": done before, kept"; :()];
      r:?[t;enlist(=;.Q.pf;p);0b;()];
      r:(cols[r] except .Q.pf)#r;
      .kdbmig.csv[out;d,".csv";r];
      .kdbmig.file[out;d,".done"] 0: enlist string count r;
      -1 "export ",string[t]," ",string[p],": ",string count r;
      }[out;t] each .Q.pv}[out] each pt;
  {[out;t]
    d:"export/",string t;
    if[.kdbmig.done[out;d,".done"]; -1 "export ",string[t],": done before, kept"; :()];
    .kdbmig.csv[out;d,".csv";value t];
    .kdbmig.file[out;d,".done"] 0: enlist string count value t;
    -1 "export ",string[t],": ",string count value t;}[out] each ts except pt;}

.kdbmig.reference:{[out;qfile]
  {[out;line]
    d:.j.k line; id:d`id;
    r:@[value;d`q;{(`kdbmig_error;x)}];
    $[(2=count r) and `kdbmig_error~first r; -1 "reference ",id,": error ",last r;
      .Q.qt r; [.kdbmig.csv[out;"reference/",id,".csv";r]; -1 "reference ",id,": ",string count r];
      -1 "reference ",id,": result is not a table, skipped"];
    }[out] each read0 hsym `$qfile;}

/ access control: the user names of the -u/-U file (one user:password per line,
/ q/basics/cmdline; only the names are written, passwords stay here), and the
/ source of the message handlers that check users and queries (q/ref/dotz),
/ except kdb+'s own definitions, which are written in k
.kdbmig.perms:{[out]
  a:.z.X; i:first where a in ("-u";"-U");
  f:$[(not null i) and (i+1)<count a; a i+1; ""];
  users:$[(count f) and not f~enlist "1"; @[{`$first each ":" vs' read0 hsym `$x};f;{`$()}]; `$()];
  hs:`.z.pw`.z.pg`.z.ps`.z.po`.z.pc`.z.ph`.z.pp`.z.pm`.z.ws`.z.wo`.z.wc`.z.ac;
  hs:hs where {@[{get x;1b};x;0b]} each hs;
  srcs:.kdbmig.src each hs;
  k:{"k)"~2#x} each srcs;
  {[out;h;s] .kdbmig.file[out;"permissions/handlers/",(1_string h),".q"] 0: enlist string[h],":",s}[out]'[hs where not k;srcs where not k];
  info:`user_file`users`handlers`builtin!(f;users;hs where not k;hs where k);
  .kdbmig.file[out;"permissions/found.json"] 0: enlist .j.j info;
  -1 "permissions: ",string[count users]," users, handlers: ",", " sv string hs where not k;}

.kdbmig.run:{[o]
  out:o`out;
  .kdbmig.meta out;
  .kdbmig.perms out;
  if[not `noexport in key o; .kdbmig.export[out;$[`tables in key o; `$"," vs o`tables; `$()]]];
  if[`queries in key o; .kdbmig.reference[out;o`queries]];
  -1 "kdbmig capture written to ",out;}

.kdbmig.o:.Q.opt .z.x;
if[`out in key .kdbmig.o;
  o:{$[10h=type x; x; 0=count x; x; first x]} each .kdbmig.o;
  / \l on a database changes the working directory: make paths absolute first
  absp:{$["/"=first x; x; (first system "cd"),"/",x]};
  o[`out]:absp o`out;
  if[`queries in key o; o[`queries]:absp o`queries];
  if[`db in key o; system "l ",o`db];
  .kdbmig.run o;
  exit 0];
