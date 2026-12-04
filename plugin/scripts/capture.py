#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyarrow==26.0.1", "numpy==2.5.5"]
# ///
"""Collect everything a migration needs from kdb+, without typing q.

Over IPC, from where the plugin runs, against a running kdb+ process
(an HDB, an RDB or a gateway):

  discover   tables, their meta, partitions and row counts, every q function
             with its source  ->  meta/<table>.csv, functions/<name>.q,
             inventory.json
  attach     add to each line of queries.jsonl the source of the q functions
             it calls (transitively), as the translator needs
  reference  run each query of queries.jsonl on kdb+ and save the result as
             reference/<id>.csv (the harness's ground truth)
  export     copy tables to Parquet, one directory per table and partition,
             in the layout assess/stage/load read; for small and medium
             databases (everything crosses one connection)

Without network access to kdb+, or for large HDBs:

  script     write kdbmig_capture.q, which does discover, export (q CSV) and
             reference on the kdb+ host itself in one command

Only reading q is sent (tables[], meta, .Q.pf, .Q.pv, .Q.cn, \\f, value of
a function, select). `reference` runs the customer's own queries, so it
costs what they cost: run it against a replica or out of hours.

Credentials: KDB_USER and KDB_PASSWORD in the environment (never on the
command line). --kdb is host:port, or tcps://host:port for a kdb+ started
with -E 1 or -E 2 (TLS); TLS is set up as a q client sets it up, from the
environment (code.kx.com/q/kb/ssl): KX_SSL_CA_CERT_FILE or
KX_SSL_CA_CERT_PATH for a private CA (else the system's trusted CAs),
SSL_VERIFY_SERVER=HOSTIP to also check the host name, NO for a self-signed
demo server only, KX_SSL_CERT_FILE and KX_SSL_KEY_FILE when kdb+ requires a
client certificate. Usage:
  uv run capture.py discover  --kdb host:port --out DIR
  uv run capture.py attach    --functions DIR/functions --queries queries.jsonl
  uv run capture.py reference --kdb host:port --queries queries.jsonl --out reference
  uv run capture.py export    --kdb host:port --out export [--tables a,b] [--chunk 1000000]
                              [--workers N] [--restart]
`export` resumes: rerun it after an interruption and it fetches only the
pages not yet on disk. --workers exports partitions over N connections.
  uv run capture.py script    --out kdbmig_capture.q
  uv run capture.py script    --kind listen --out kdbmig_listen.q   (see the discover skill)
  uv run capture.py listen start  --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log [--seconds 600]
  uv run capture.py listen status|stop --kdb host:port
  uv run capture.py listen fetch  --kdb host:port --log /path/on/kdb/host/kdbmig_listen.log --out kdbmig_listen.log
`listen` writes kdbmig_listen.q on the kdb+ host through the connection, loads
it and starts it (with --seconds it stops itself at the first message after
the deadline), stops it and checks every handler is as it was before, and
copies the log back: the whole workload capture runs over IPC.
q facts used are from code.kx.com/q: tables, meta, .Q.qp, .Q.pf, .Q.pv,
.Q.cn, .Q.ind (paging a partition with `i within`), \\f, key on `, value
of a lambda (source is its last item), .Q.s1, .Q.qt.
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
import re
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402
from kdbmig.qipc import (NULL_INT, Connection, QAtom, QDict, QError, QTable, QVector, connect,  # noqa: E402
                         parse_address, tls_context)

EPOCH_DAYS = 10957                      # 2000.01.01 - 1970.01.01 in days
EPOCH_NS = EPOCH_DAYS * 86_400 * 10**9

FN_SOURCE = "{f:get x; $[100h=type f; last value f; .Q.s1 f]}"
# A query's result as a table, with how it was made one (q/ref/dict, q/ref/flip, q/ref/join):
#   table       a table; a keyed table unkeyed (0!)
#   keyed_rows  a dictionary keyed by a table whose values are per-key dictionaries (the pivot
#               idiom `exec P#(k!v) by s from t`): each key row joined to its value row
#   columns     a column dictionary (`a`b!(...;...)): flipped
#   key_value   any other dictionary (`exec last p by s`): two columns, key and value
#   value       an atom or a list, as is
FN_SHAPED = ("{r:value x; $[.Q.qt r; (`table;0!r); 99h<>type r; (`value;r);"
             " 98h=type key r; @[{(`keyed_rows;(key x),'value x)};r;{[r;e] (`key_value;flip `key`value!(key r;value r))}[r]];"
             " @[{flip x;1b};r;0b]; (`columns;flip r); (`key_value;flip `key`value!(key r;value r))]}")
FN_RESULT = "{last " + FN_SHAPED + " x}"
# The same shaping applied to a value already computed (a result another user received).
FN_SHAPE_VALUE = FN_SHAPED.replace("{r:value x;", "{r:x;", 1)
# A call written as text, `f[a;b]` or `f a`, as the list a client sends: (`f;a;b), with the
# arguments evaluated. Entitlement handlers often admit only that form for non-admin users
# (value on a list whose first item is a symbol applies the function it names, q/ref/value).
FN_AS_LIST = ("{p:parse x; if[not -11h=type f:first p; '\"not a call to a named function\"];"
              " if[not 100h<=type value f; '\"not a call to a named function\"];"
              " (f;eval each 1_p)}")


def sym(s: str) -> QAtom:
    return QAtom("s", s)


def lit(name: str) -> str:
    """A q table or column name as written in a q expression."""
    if not re.fullmatch(r"[.A-Za-z][.A-Za-z0-9_]*", name):
        raise ValueError(f"unsupported q name {name!r}")
    return name


# ---------------------------------------------------------------- q text

def _date(days: int) -> dt.date:
    return dt.date(2000, 1, 1) + dt.timedelta(days=int(days))


def _hms(ns: int, frac_digits: int) -> str:
    s, frac = divmod(ns, 10**9)
    out = f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}"
    if frac_digits:
        out += "." + f"{frac:09d}"[:frac_digits]
    return out


def q_text(t: str, v) -> str:
    """One value in q's text form, as the harness reads q CSV (full
    precision; nulls empty; float infinities 0w/-0w)."""
    if t in NULL_INT and v == NULL_INT[t]:
        return ""
    if t == "b":
        return "1" if v else "0"
    if t == "x":  # two hex digits, as q writes a byte ("X"$"42" is 0x42, q/ref/tok)
        return f"{int(v):02x}"
    if t in "hij":
        return str(int(v))
    if t in "ef":
        v = float(v)
        if math.isnan(v):
            return ""
        if math.isinf(v):
            return "0w" if v > 0 else "-0w"
        r = repr(v)
        return r[:-2] if r.endswith(".0") else r
    if t == "c":
        return v if v != " " else ""
    if t in "sC":
        return v
    if t == "g":
        return "" if v == "00000000-0000-0000-0000-000000000000" else v
    if t == "p":
        d, ns = divmod(int(v), 86_400 * 10**9)
        return f"{_date(d):%Y.%m.%d}D{_hms(ns, 9)}"
    if t == "d":
        return f"{_date(v):%Y.%m.%d}"
    if t == "m":
        y, mo = divmod(int(v), 12)
        return f"{2000 + y}.{mo + 1:02}m"
    if t == "z":
        if math.isnan(v):
            return ""
        ms = round(float(v) * 86_400_000)
        d, r = divmod(ms, 86_400_000)
        return f"{_date(d):%Y.%m.%d}T{_hms(r * 10**6, 3)}"
    if t == "n":
        sign, ns = ("-", -int(v)) if v < 0 else ("", int(v))
        d, r = divmod(ns, 86_400 * 10**9)
        return f"{sign}{d}D{_hms(r, 9)}"
    if t == "u":
        return f"{int(v) // 60:02}:{int(v) % 60:02}"
    if t == "v":
        return _hms(int(v) * 10**9, 0)
    if t == "t":
        return _hms(int(v) * 10**6, 3)
    return str(v)


def column_text(col) -> list:
    if isinstance(col, QVector):
        if col.t == "c":  # a char column arrives as one string
            return [q_text("c", ch) for ch in col.data]
        return [q_text(col.t, v) for v in col.data]
    out = []  # general list: strings, or nested vectors
    for item in col:
        if isinstance(item, QVector) and item.t == "c":
            out.append(item.data)
        elif isinstance(item, QVector):
            out.append("[" + ",".join(q_text(item.t, v) for v in item.data) + "]")
        elif isinstance(item, QAtom):
            out.append(q_text(item.t, item.value))
        else:
            out.append(str(item))
    return out


def write_q_csv(result, path: Path) -> int:
    if isinstance(result, QTable):
        cols, data = result.columns, result.data
    elif isinstance(result, QVector):
        cols, data = ["x"], [result]
    elif isinstance(result, QAtom):
        cols, data = ["x"], [QVector(result.t, [result.value])]
    else:
        raise ValueError(f"result is a {type(result).__name__}, not a table")
    texts = [column_text(c) for c in data]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(zip(*texts))
    return len(texts[0]) if texts else 0


# ---------------------------------------------------------------- Arrow

def _mask(col: QVector):
    return col.data == NULL_INT[col.t] if col.t in NULL_INT else None


NESTED_ARROW = {"C": pa.string(), "S": pa.list_(pa.string()), "E": pa.list_(pa.float64()),
                "F": pa.list_(pa.float64())}
NESTED_ARROW.update({t: pa.list_(pa.int64()) for t in "HIJX"})


def to_arrow(col, qtype: str = None) -> pa.Array:
    """A q column in the raw layout the plugin loads (meta gives the q type):
    timestamps, dates, timespans and times as Arrow temporals; months,
    minutes and seconds as their raw int32; datetimes as raw float days;
    guids as 16 bytes; nulls as Arrow nulls. qtype (meta's t) decides the
    type of a list column whose page holds no typed item (an empty page)."""
    if isinstance(col, list):  # strings or nested lists
        first = next((x for x in col if isinstance(x, QVector)), None)
        if first is None and qtype in NESTED_ARROW:
            return pa.array([None if x is None else ([] if qtype != "C" else "") for x in col],
                            NESTED_ARROW[qtype])

        def items(x):
            # an empty item can be a typed empty vector or the empty general list () (type 0)
            if isinstance(x, QVector):
                return x
            return QVector(first.t if first else "c", [] if first is None or first.t in "sc" else np.array([]))
        if first is None or first.t == "c":
            return pa.array([x.data if isinstance(x, QVector) else ("" if x == [] else None) for x in col],
                            pa.string())
        if first.t == "s":
            return pa.array([list(items(x).data) for x in col], pa.list_(pa.string()))
        if first.t in "hijx":
            return pa.array([[None if (first.t in NULL_INT and v == NULL_INT[first.t]) else int(v)
                              for v in items(x).data] for x in col], pa.list_(pa.int64()))
        return pa.array([[float(v) for v in items(x).data] for x in col], pa.list_(pa.float64()))
    t, a, m = col.t, col.data, _mask(col)
    if t == "b":
        return pa.array(a.astype(bool))
    if t == "x":
        return pa.array(a, pa.uint8())
    if t in "hij":
        return pa.array(a, mask=m)
    if t in "ef":
        return pa.array(a)
    if t == "c":
        return pa.array(list(a), pa.string())
    if t == "s":
        return pa.array(a, pa.string()).dictionary_encode()
    if t == "g":
        return pa.array([None if v == "00000000-0000-0000-0000-000000000000" else bytes.fromhex(v.replace("-", ""))
                         for v in a], pa.binary(16))
    if t == "p":
        return pa.array(a + EPOCH_NS, pa.timestamp("ns"), mask=m)
    if t == "d":
        return pa.array((a + EPOCH_DAYS).astype("int32"), pa.date32(), mask=m)
    if t == "n":
        return pa.array(a, pa.duration("ns"), mask=m)
    if t == "t":
        return pa.array(a, pa.time32("ms"), mask=m)
    if t in "muv":
        return pa.array(a, pa.int32(), mask=m)
    if t == "z":
        return pa.array(a, pa.float64())
    raise ValueError(f"no Arrow mapping for q type {t}")


# ---------------------------------------------------------------- commands

def table_vec(x) -> list:
    return list(x.data) if isinstance(x, QVector) else []


def discover(a):
    out = a.out
    inv = {"kdb": a.kdb, "tables": {}, "functions": []}
    with connect(a.kdb) as c:
        tables = table_vec(c.query("tables[]"))
        parted = {t for t in tables
                  if (r := c.call("{.Q.qp value x}", sym(t))) is not None
                  and isinstance(r, QAtom) and r.t == "b" and r.value}
        pf, pv = None, []
        if parted:
            pf = c.query(".Q.pf").value
            pvv = c.query(".Q.pv")
            pv = [q_text(pvv.t, v) for v in pvv.data]
        for t in tables:
            meta = c.call("{0!meta x}", sym(t))
            write_q_csv(meta, out / "meta" / f"{t}.csv")
            info = {"columns": table_vec(meta.data[0]), "partitioned": t in parted}
            if t in parted:
                counts = c.call("{.Q.cn value x}", sym(t))
                info.update(partition_field=pf, partitions=dict(zip(pv, [int(n) for n in counts.data])),
                            rows=int(np.sum(counts.data)))
            else:
                info["rows"] = int(c.call("{count value x}", sym(t)).value)
            inv["tables"][t] = info
            print(f"table {t}: {info['rows']:,} rows" + (f", {len(pv)} {pf} partitions" if t in parted else ""))
            journal.record("capture", "discovered table", subject=f"table:{t}", input=a.kdb,
                           output={"columns": dict(zip(info["columns"], table_vec(meta.data[1]))),
                                   "rows": info["rows"], "partitioned": info["partitioned"],
                                   "partitions": len(pv) if t in parted else None},
                           evidence=journal.file_ref(out / "meta" / f"{t}.csv"), status="captured")
        # single-letter namespaces are reserved for KX (code.kx.com/q/ref/dotq, dotz, doth)
        spaces = [""] + [n for n in table_vec(c.query("key `")) if len(n) > 1]
        fdir = out / "functions"
        fdir.mkdir(parents=True, exist_ok=True)
        for ns in spaces:
            names = table_vec(c.query(f'system "f {"." + ns if ns else ""}"'))
            for n in names:
                full = f".{ns}.{n}" if ns else n
                try:
                    src = c.call(FN_SOURCE, sym(full))
                except QError as e:
                    print(f"function {full}: no source ({e})")
                    journal.record("capture", "function source", subject=f"function:{full}",
                                   status="no source", evidence=str(e))
                    continue
                text = src.data if isinstance(src, QVector) else str(src)
                fpath = fdir / f"{full.lstrip('.')}.q"
                fpath.write_text(f"{full}:{text}\n", encoding="utf-8")
                inv["functions"].append(full)
                journal.record("capture", "function source", subject=f"function:{full}", output=text,
                               evidence=journal.file_ref(fpath), status="captured")
    (out / "inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
    print(f"discover: {len(inv['tables'])} tables, {len(inv['functions'])} functions -> {out}")


def attach(a):
    """Add `functions` (q source) to each queries.jsonl line, following calls
    between functions."""
    src = {}
    for f in sorted(a.functions.glob("*.q")):
        text = f.read_text(encoding="utf-8")
        src[text.split(":", 1)[0]] = text.rstrip("\n")
    names = sorted(src, key=len, reverse=True)

    def uses(text):
        return {n for n in names if re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w])", text)}

    lines = [json.loads(x) for x in a.queries.read_text().splitlines() if x.strip()]
    n = 0
    for q in lines:
        need, todo = set(), uses(q["q"])
        while todo:
            f = todo.pop()
            if f not in need:
                need.add(f)
                todo |= uses(src[f].split(":", 1)[1]) - need
        if need:
            q["functions"] = "\n\n".join(src[f] for f in sorted(need)) + "\n"
            n += 1
            journal.record("capture", "attach q function source", subject=f"query:{q['id']}",
                           input=q["q"], output=sorted(need),
                           note="functions the query calls, directly or through other functions")
    a.queries.write_text("".join(json.dumps(q) + "\n" for q in lines))
    print(f"attach: function source added to {n} of {len(lines)} queries")


SHAPE_NOTE = {
    "keyed_rows": "kdb+ returned a dictionary of per-key dictionaries (pivot): captured as the key columns "
                  "followed by the value columns",
    "columns": "kdb+ returned a column dictionary: captured flipped into a table",
    "key_value": "kdb+ returned a dictionary: captured as two columns, key and value",
}


def connect_as(spec, user):
    """Log in as another kdb+ user, the password from KDB_PASSWORD_<USER> (never an argument)."""
    var = "KDB_PASSWORD_" + re.sub(r"\W", "_", user).upper()
    if var not in os.environ:
        sys.exit(f"--as-user {user}: set {var} in the environment")
    host, port, tls = parse_address(spec)
    return Connection(host, port, user=user, password=os.environ[var], tls=tls_context() if tls else None)


def call_list(admin, text):
    """A query written as a call to a named function, as the list a client sends:
    [`f, arg, ...]. Raises QError when the text is not such a call."""
    f, args = admin.call(FN_AS_LIST, text)
    if isinstance(args, QVector):  # all arguments of one type arrive as a vector: split it
        args = [QAtom(args.t, v) for v in args.data]
    return [f, *args]


def run_as_user(admin, user_conn, text):
    """Run a query as an entitled user the way their clients do: the function call as a
    list (handlers often refuse text or lambdas from non-admin users), falling back to
    the text when it is not a call to a named function. The result is shaped by the
    capture login, like the main run's."""
    try:
        msg = call_list(admin, text)
    except QError:
        msg = None
    try:
        if msg is None:
            return user_conn.call(FN_SHAPED, text)
        r = user_conn.query(msg)
    except QError as e:
        raise UserRefused(str(e)) from e
    return admin.call(FN_SHAPE_VALUE, r)


class UserRefused(Exception):
    """kdb+ answered the user's own call with an error: for an entitled user that is
    the reference (QuestDB must refuse it too), not a failed capture."""


def reference(a):
    lines = [json.loads(x) for x in a.queries.read_text().splitlines() if x.strip()]
    ok, shaped = 0, False
    if a.as_user:  # an entitled user's own view: the ground truth for that user's row filters
        shaped = None  # the shape is the query's, recorded by the run as the main user
    admin = connect(a.kdb) if a.as_user else None
    with (connect_as(a.kdb, a.as_user) if a.as_user else connect(a.kdb)) as c:
        for q in lines:
            if a.ids and q["id"] not in a.ids:
                continue
            try:
                kind, r = run_as_user(admin, c, q["q"]) if admin else c.call(FN_SHAPED, q["q"])
                n = write_q_csv(r, a.out / f"{q['id']}.csv")
                kind = kind.value
                note = SHAPE_NOTE.get(kind)
                if note and shaped is not None:  # metadata, not output: the translator returns the same shape
                    q["result"], shaped = kind, True
                print(f"{q['id']}: {n} rows" + (f" ({note})" if note else ""))
                ok += 1
                journal.record("capture", "reference output from kdb+" + (f" as {a.as_user}" if a.as_user else ""),
                               subject=f"query:{q['id']}", input=q["q"],
                               output=journal.file_ref(a.out / f"{q['id']}.csv"),
                               note=note, status="reference captured", evidence={"rows": n})
            except UserRefused as e:
                a.out.mkdir(parents=True, exist_ok=True)
                (a.out / f"{q['id']}.refused").write_text(str(e) + "\n")
                print(f"{q['id']}: refused for {a.as_user} ({e}): recorded as this user's reference")
                ok += 1
                journal.record("capture", f"reference: kdb+ refused it for {a.as_user}",
                               subject=f"query:{q['id']}", input=q["q"],
                               output=journal.file_ref(a.out / f"{q['id']}.refused"),
                               status="refusal captured", evidence=str(e))
            except (QError, ValueError) as e:
                print(f"{q['id']}: not captured ({e})")
                journal.record("capture", "reference output from kdb+", subject=f"query:{q['id']}",
                               input=q["q"], status="reference not captured", evidence=str(e))
    if admin:
        admin.close()
    if shaped:
        a.queries.write_text("".join(json.dumps(q) + "\n" for q in lines))
    print(f"reference: {ok} of {len(lines)} captured -> {a.out}")


def export_name(t: str) -> str:
    """Directory (and so QuestDB table) name for a q table: .perm.users -> perm_users."""
    return t.lstrip(".").replace(".", "_")


def export(a):
    """One job per table, or per partition of a partitioned table. Jobs run
    on --workers connections; each page is written atomically and kept on a
    rerun, so an interrupted export resumes where it stopped."""
    only = set(a.tables.split(",")) if a.tables else None
    jobs, tables = [], []
    with connect(a.kdb) as c:
        tables = [t for t in table_vec(c.query("tables[]")) if not only or t in only]
        # tables[] lists the root namespace only; namespaced tables (entitlements such as
        # .perm.users) are exported when named in --tables
        tables += sorted(x for x in (only or ()) if x.startswith(".") and x not in tables)
        for t in tables:
            d = a.out / export_name(t)
            meta = c.call("{0!meta x}", sym(t))
            qtypes = dict(zip(table_vec(meta.data[0]), table_vec(meta.data[1])))
            parted = c.call("{.Q.qp value x}", sym(t))
            if isinstance(parted, QAtom) and parted.t == "b" and parted.value:
                pf = c.query(".Q.pf").value
                pvv = c.query(".Q.pv")
                counts = c.call("{.Q.cn value x}", sym(t)).data
                for v, n in zip(pvv.data, counts):
                    if a.partitions and q_text(pvv.t, v) not in a.partitions:
                        continue
                    part = q_text(pvv.t, v).rstrip("m")
                    sel = f"{lit(pf)}={q_text(pvv.t, v)}"
                    jobs.append((t, f"select from {lit(t)} where {sel}", int(n), d / part, pf, qtypes))
            else:
                n = int(c.call("{count value x}", sym(t)).value)
                jobs.append((t, f"0!select from {lit(t)}", n, d, None, qtypes))

    local = threading.local()
    conns, lock = [], threading.Lock()

    def run(job):
        if not hasattr(local, "c"):
            local.c = connect(a.kdb)
            with lock:
                conns.append(local.c)
        t, select, n, dest, drop, qtypes = job
        return export_rows(local.c, t, select, n, dest, a.chunk, drop=drop, qtypes=qtypes, restart=a.restart)

    try:
        with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
            done = list(pool.map(run, jobs))
    finally:
        for c in conns:
            c.close()
    for t in tables:
        align_empty_files(t, a.out / export_name(t))
    fetched, kept = sum(d[0] for d in done), sum(d[1] for d in done)
    print(f"export: {len(tables)} tables, {len(jobs)} parts, {fetched} pages fetched, {kept} kept -> {a.out}")


def align_empty_files(t, tdir: Path):
    """Give empty files the schema of the table's files with rows. meta reads
    only the first item of each column (q/ref/meta) and a partitioned table's
    prototype is its latest partition (q/ref/dotq .Q.bv), so a list column
    can have no type in meta, and an empty page cannot show one either."""
    files = sorted(tdir.rglob("*.parquet"))
    full = next((f for f in files if pq.ParquetFile(f).metadata.num_rows), None)
    if full is None:
        return
    schema = pq.ParquetFile(full).schema_arrow
    for f in files:
        pf = pq.ParquetFile(f)
        if pf.metadata.num_rows == 0 and not pf.schema_arrow.equals(schema):
            pq.write_table(schema.empty_table(), f)
            journal.record("capture", "align empty file schema", subject=f"table:{t}", output=str(f),
                           note="empty partition: column types taken from the table's files with rows, "
                                "since meta gives none for list columns of an empty latest partition")


HANDLERS = (".z.pw", ".z.pg", ".z.ps", ".z.po", ".z.pc", ".z.ph", ".z.pp", ".z.pm", ".z.ws", ".z.wo", ".z.wc",
            ".z.ac")
USER_NAMES = '{`$first each ":" vs\' read0 hsym `$x}'  # names only: passwords never leave the kdb+ host


def permissions(a):
    """What access control in kdb+ is made of: the user names of the -u/-U
    file (q/basics/cmdline: one user:password per line; only the names are
    read, on the kdb+ side), and the source of the message handlers that
    check users and queries (q/ref/dotz). Writes permissions/."""
    # --out is the migration directory; a path already named permissions/ is taken as the target
    out = a.out if a.out.name == "permissions" else a.out / "permissions"
    (out / "handlers").mkdir(parents=True, exist_ok=True)
    found = {"kdb": a.kdb, "user_file": None, "users": [], "handlers": [], "notes": []}
    with connect(a.kdb) as c:
        args = [x.data if isinstance(x, QVector) else str(x) for x in c.query(".z.X")]
        for flag in ("-U", "-u"):
            if flag in args and args.index(flag) + 1 < len(args) and args[args.index(flag) + 1] != "1":
                found["user_file"] = f"{flag} {args[args.index(flag) + 1]}"
                try:
                    found["users"] = table_vec(c.call(USER_NAMES, args[args.index(flag) + 1]))
                except QError as e:
                    found["notes"].append(
                        f"could not read the user file over IPC ({e}); -u blocks file access for remote "
                        f"handles: run kdbmig_capture.q on the host, which reads it locally")
                break
        if not found["user_file"]:
            found["notes"].append("no -u/-U user file on the command line (.z.X): users may be checked by "
                                  ".z.pw, by an external system, or not at all")
        for h in HANDLERS:
            try:
                src = c.call(FN_SOURCE, sym(h))
            except QError:
                continue  # not defined: kdb+'s default
            text = src.data if isinstance(src, QVector) else str(src)
            if text.startswith("k)"):  # kdb+'s own definition (written in k), not the customer's
                found.setdefault("builtin", []).append(h)
                continue
            (out / "handlers" / f"{h.lstrip('.')}.q").write_text(f"{h}:{text}\n", encoding="utf-8")
            found["handlers"].append(h)
            journal.record("capture", "access control handler source", subject=f"permission:{h}", output=text,
                           note="custom handler: read it for user and query checks to map", status="captured")
    (out / "found.json").write_text(json.dumps(found, indent=1) + "\n")
    journal.record("capture", "kdb+ access control", subject="permission:kdb+",
                   output={k: found[k] for k in ("user_file", "handlers")},
                   evidence={"users": len(found["users"])}, note="; ".join(found["notes"]) or None,
                   status="captured")
    print(f"permissions: {len(found['users'])} users ({found['user_file'] or 'no user file'}), "
          f"handlers {found['handlers'] or 'none'}, kdb+ built-ins {found.get('builtin') or 'none'} -> {out}")
    for n in found["notes"]:
        print("  note:", n)


STATE = "_kdbmig_export.json"


def page_file(dest: Path, k: int) -> Path:
    # zero-padded so file name order is page order (row order matters: ties keep arrival order)
    return dest / f"part-{k:06d}.parquet"


def export_rows(c, t, select, n, dest: Path, chunk: int, drop=None, qtypes=None, restart=False):
    """Page with `i within` (as q/ref/dotq .Q.ind advises for row intervals
    of a partition) and write one Parquet file per page. A page already on
    disk with the expected row count is kept, unless the source's row count
    or the page size changed since it was written (then the part starts
    over). Returns (pages fetched, pages kept)."""
    state = {"select": select, "rows": n, "chunk": chunk}
    sf = dest / STATE
    if dest.exists() and (restart or not sf.exists() or json.loads(sf.read_text()) != state):
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    sf.write_text(json.dumps(state) + "\n")
    starts = list(range(0, n, chunk)) or [0]
    fetched = kept = 0
    for k, start in enumerate(starts):
        f = page_file(dest, k)
        want = max(0, min(start + chunk, n) - start)
        if f.exists():
            try:
                if pq.ParquetFile(f).metadata.num_rows == want:
                    kept += 1
                    continue
            except Exception:  # noqa: BLE001 - a damaged page is fetched again
                pass
        cond = f"i within ({start};{min(start + chunk, n) - 1})"
        q = f"{select}, {cond}" if " where " in select else f"{select} where {cond}"
        r = c.query(q)
        if not isinstance(r, QTable):
            raise ValueError(f"{t}: {q} did not return a table")
        if r.rows != want:
            raise ValueError(f"{t}: {q} returned {r.rows} rows, expected {want}: the source changed during "
                             f"the export; rerun to start this part over")
        cols = [(name, col) for name, col in zip(r.columns, r.data) if name != drop]
        tmp = f.with_suffix(".tmp")
        pq.write_table(pa.table({name: to_arrow(col, (qtypes or {}).get(name)) for name, col in cols}), tmp)
        tmp.replace(f)  # a page is either complete or absent
        fetched += 1
    for stray in dest.glob("part-*.parquet"):  # pages beyond the current count
        if int(stray.stem.split("-")[1]) >= len(starts):
            stray.unlink()
    print(f"  {t}: {n:,} rows -> {dest} ({len(starts)} files: {fetched} fetched, {kept} kept)", flush=True)
    journal.record("capture", "export to Parquet", subject=f"table:{t}", input=select,
                   output={"dir": str(dest), "files": len(starts), "rows": n, "fetched": fetched, "kept": kept},
                   note=f"partition column {drop} not stored in the files (it is the directory name)" if drop else None,
                   status="exported")
    return fetched, kept


def script(a):
    name = {"capture": "kdbmig_capture.q", "listen": "kdbmig_listen.q"}[a.kind]
    shutil.copy(Path(__file__).resolve().parent / "q" / name, a.out)
    print(f"wrote {a.out}; read its header for how to run it on the kdb+ side")


def q_str(s):
    return QVector("c", s)


def as_py(x):
    if isinstance(x, QDict):
        vals = [as_py(v) for v in x.values] if isinstance(x.values, list) else as_py(x.values)
        return dict(zip(x.keys.data, vals))
    if isinstance(x, QAtom):
        if x.t == "b":
            return bool(x.value)
        if x.t == "p" and isinstance(x.value, int):  # ns since 2000.01.01; min long is null
            return None if x.value == -2**63 else (dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)
                                                     + dt.timedelta(microseconds=x.value // 1000)).isoformat()
        return None if x.value is None else (x.value.isoformat() if hasattr(x.value, "isoformat") else x.value)
    if isinstance(x, QVector):
        if x.t == "c":
            return x.data
        return [bool(v) for v in x.data] if x.t == "b" else (x.data.tolist() if hasattr(x.data, "tolist")
                                                               else list(x.data))
    return x


LISTEN_WRITE = '{[path;lines] (hsym `$path) 0: lines; system "l ",path; path}'
LISTEN_START = "{[path;secs] $[secs>0; .kdbmig.listenFor[path;secs]; .kdbmig.listen path]}"  # not `log`: a q keyword


def listen(a):
    """Run the workload listener on a kdb+ process over IPC: no one types q.
    start: write kdbmig_listen.q on the kdb+ host (next to the log, through
    the handle), load it and start it, with --seconds as a deadline it
    enforces itself; status; stop: restore the handlers and check each is as
    it was; fetch: copy the log here."""
    with connect(a.kdb) as c:
        if a.action == "start":
            if not a.log:
                sys.exit("listen start: --log (a path on the kdb+ host) is required")
            lines = (Path(__file__).resolve().parent / "q" / "kdbmig_listen.q").read_text().splitlines()
            path = a.script or str(Path(a.log).parent / "kdbmig_listen.q")
            try:
                c.call(LISTEN_WRITE, q_str(path), [q_str(x) for x in lines])
            except QError as e:
                sys.exit(f"listen start: could not write and load {path} on the kdb+ host ({e}); with -u, "
                         f"use paths inside the process's working directory (--log, --script)")
            st = as_py(c.call(LISTEN_START, q_str(a.log), QAtom("j", int(a.seconds or 0))))
            print(f"listen: started on {a.kdb}: {st}", flush=True)
            journal.record("discover", "listener loaded and started over IPC", subject="migration:listener",
                           input={"kdb": a.kdb, "log": a.log, "script": path, "seconds": a.seconds},
                           evidence=st, note="changes the process's message handlers until stopped; "
                           + (f"stops itself at the first message after {a.seconds} s" if a.seconds else
                              "runs until listen stop"), status="listening")
        elif a.action == "status":
            if not as_py(c.query("`status in key `.kdbmig")):
                print("listen: the listener is not loaded on this process")
            else:
                print(f"listen: {as_py(c.query('.kdbmig.status[]'))}")
        elif a.action == "stop":
            if not as_py(c.query("`check in key `.kdbmig")):
                print("listen: the listener is not loaded on this process (already stopped and removed)")
                return
            try:
                check = as_py(c.query(".kdbmig.stop[]"))
                how = "stopped"
            except QError as e:
                if "not listening" not in str(e):
                    raise
                check = as_py(c.query(".kdbmig.check[]"))  # it stopped itself at its deadline
                how = "had already stopped at its deadline"
            bad = [k for k, ok in check.items() if not ok]
            removed = ""
            if not bad:
                # leave nothing behind: delete every .kdbmig member (q keeps the empty
                # context name; deleting the namespace itself is not possible with delete)
                left = as_py(c.query("![`.kdbmig;();0b;`symbol$()]; count key `.kdbmig"))
                removed = ("; .kdbmig functions removed" if left == 0
                           else f"; {left} .kdbmig members could not be removed")
            msg = (f"listener {how}; handlers as before: {check}"
                   + (f"; NOT restored: {bad}" if bad else "") + removed
                   + (f"; the script and log stay at {Path(a.log).parent} on the kdb+ host" if a.log else ""))
            print(("WARNING " if bad else "listen: ") + msg, flush=True)
            journal.record("discover", "listener stopped, handlers checked", subject="migration:listener",
                           input={"kdb": a.kdb}, evidence=check, note=msg,
                           status="handlers restored" if not bad else "handlers NOT restored")
            if bad:
                sys.exit(1)
        elif a.action == "fetch":
            if not (a.log and a.out):
                sys.exit("listen fetch: --log (on the kdb+ host) and --out (here) are required")
            r = c.call("{read0 hsym `$x}", q_str(a.log))
            rows = [v.data for v in r] if isinstance(r, list) else []
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text("".join(x + "\n" for x in rows))
            print(f"listen: {len(rows):,} lines -> {a.out}")
            journal.record("discover", "fetch the listener log", subject="migration:listener",
                           input=a.log, output=journal.file_ref(a.out), evidence={"lines": len(rows)},
                           status="fetched")


def kdb_address(spec):
    try:
        parse_address(spec)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))
    return spec


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover")
    s.add_argument("--kdb", required=True, type=kdb_address)
    s.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("attach")
    s.add_argument("--functions", type=Path, required=True)
    s.add_argument("--queries", type=Path, required=True)
    s = sub.add_parser("reference")
    s.add_argument("--kdb", required=True, type=kdb_address)
    s.add_argument("--queries", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--ids", type=lambda x: set(x.split(",")))
    s.add_argument("--as-user", help="run the queries as this kdb+ user (password from KDB_PASSWORD_<USER>): "
                                     "per-user references for entitlement-filtered queries")
    s = sub.add_parser("export")
    s.add_argument("--kdb", required=True, type=kdb_address)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--tables")
    s.add_argument("--chunk", type=int, default=1_000_000)
    s.add_argument("--workers", type=int, default=1,
                   help="parallel connections to kdb+ (each one is load on it: agree the number with its owner)")
    s.add_argument("--restart", action="store_true", help="export everything again instead of resuming")
    s.add_argument("--partitions", type=lambda x: set(x.split(",")),
                   help="only these partitions of partitioned tables, as q writes them: 2026.07.02,2026.07.03")
    s = sub.add_parser("permissions")
    s.add_argument("--kdb", required=True, type=kdb_address)
    s.add_argument("--out", type=Path, required=True,
                   help="the migration directory; output goes to its permissions/")
    s = sub.add_parser("script")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--kind", choices=["capture", "listen"], default="capture",
                   help="capture: kdbmig_capture.q (on-host capture); listen: kdbmig_listen.q (workload log)")
    s = sub.add_parser("listen")
    s.add_argument("action", choices=["start", "status", "stop", "fetch"])
    s.add_argument("--kdb", required=True, type=kdb_address)
    s.add_argument("--log", help="the log's path on the kdb+ host")
    s.add_argument("--script", help="where to write kdbmig_listen.q on the kdb+ host (default: next to --log)")
    s.add_argument("--seconds", type=float, help="start: stop by itself at the first message after this long")
    s.add_argument("--out", type=Path, help="fetch: local file for the log")
    a = p.parse_args()
    run = {"discover": discover, "attach": attach, "reference": reference, "export": export,
           "permissions": permissions, "script": script, "listen": listen}
    try:
        run[a.cmd](a)
    except (QError, ConnectionError, TimeoutError) as e:
        sys.exit(f"capture {a.cmd}: {e}")


if __name__ == "__main__":
    main()
