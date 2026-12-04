"""A stand-in kdb+ for testing capture.py without q.

It serves a small HDB over kdb+ IPC and answers exactly the q expressions
capture.py sends, as KX's documentation defines them:
  tables[]                          symbol vector of table names
  {.Q.qp value x}                   1b partitioned, 0b splayed, 0 otherwise (q/ref/dotq)
  .Q.pf, .Q.pv                      partition field, partition values
  {.Q.cn value x}                   row count per partition
  {count value x}                   row count
  {0!meta x}                        columns c, t, f, a; a partitioned table's
                                    virtual partition column comes first (q/ref/meta)
  key `                             namespaces; system "f [.ns]": function names
  {f:get x; $[100h=type f; ...]}    a function's source (the last item of value f)
  {r:value x; ...}                  evaluates a query: (shape; table) from canned results
  select ... where i within (a;b)   pages of a table (q/ref/dotq .Q.ind)
Anything else gets a kdb+ error, so the test fails if capture sends new q.

The data and the canned results are written in Python here; they follow q
semantics for these simple queries (keyed results sorted by key,
`wavg` = sum(w*x)/sum(w), table order sym then time within a date).

Usage: fake_kdb.py PORTFILE   (listens on a free port, writes it to PORTFILE)
"""
import datetime as dt
import re
import socket
import struct
import sys
import threading
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.qipc import (NULL_INT, QAtom, QDict, QLambda, QTable, QVector, _uncompress, decode,  # noqa: E402
                         encode, encode_error)

DAY0 = dt.date(2000, 1, 1)
NS_DAY = 86_400 * 10**9
DATES = [dt.date(2026, 7, 1), dt.date(2026, 7, 2), dt.date(2026, 7, 3)]
EMPTY = dt.date(2026, 7, 3)  # the latest partition is empty, as .Q.chk leaves a missing table
SYMS = ["AAPL", "IBM", "MSFT"]
PER_SYM = 500            # rows per sym per date: 1500 per partition


def days(d):
    return (d - DAY0).days


# ----------------------------------------------------------------- the HDB

def make_trade():
    """One dict per partition: column -> QVector or list (general list)."""
    rs = np.random.RandomState(7)
    parts = {}
    for d in DATES:
        if d == EMPTY:
            parts[d] = {k: ([] if isinstance(v, list) else QVector(v.t, "" if v.t == "c" else v.data[:0]))
                        for k, v in parts[DATES[0]].items()}
            continue
        n = PER_SYM * len(SYMS)
        sym = [s for s in SYMS for _ in range(PER_SYM)]
        # p#sym on disk: sym-major, time ascending within each sym
        t_in_day = np.concatenate([np.sort(rs.randint(9 * 3600, 16 * 3600, PER_SYM)) for _ in SYMS])
        frac = np.concatenate([rs.randint(0, 10**9, PER_SYM) for _ in SYMS])
        ns = t_in_day.astype(np.int64) * 10**9 + frac
        ns = np.concatenate([np.sort(ns[i * PER_SYM:(i + 1) * PER_SYM]) for i in range(len(SYMS))])
        time = days(d) * NS_DAY + ns  # strictly time order within each sym
        qty = rs.randint(1, 500, n).astype(np.int32)
        qty[::97] = NULL_INT["i"]
        lot = rs.randint(1, 100, n).astype(np.int16)
        lot[::89] = NULL_INT["h"]
        size = rs.randint(1, 10_000, n).astype(np.int64)  # no nulls: it is the wavg weight below
        guids = [f"{rs.randint(0, 2**32):08x}-0000-4000-8000-{rs.randint(0, 2**32):012x}" for _ in range(n)]
        guids[::113] = ["00000000-0000-0000-0000-000000000000"] * len(guids[::113])
        notes = [QVector("c", f"fill {i % 17}" if i % 23 else "") for i in range(n)]
        parts[d] = {
            "sym": QVector("s", sym, 3),
            "time": QVector("p", time),
            "price": QVector("f", np.round(100 + rs.randn(n) * 5, 4)),
            "size": QVector("j", size),
            "qty": QVector("i", qty),
            "lot": QVector("h", lot),
            "px": QVector("e", np.round(rs.rand(n) * 10, 2).astype(np.float32)),
            "flag": QVector("b", (rs.rand(n) > 0.5).astype(np.uint8)),
            "cond": QVector("c", "".join(rs.choice(list("ABCF"), n))),
            "venue": QVector("s", list(rs.choice(["XNYS", "XNAS", "BATS"], n))),
            "oid": QVector("g", guids),
            "note": notes,
            "dur": QVector("n", rs.randint(0, 5 * 10**9, n).astype(np.int64)),
            "tod": QVector("t", (t_in_day * 1000).astype(np.int32)),
        }
    return parts


TRADE = make_trade()
# meta reads the latest partition and only the first item of each column
# (q/ref/meta): with that partition empty, the string column has no type
TRADE_META = [("date", "d", ""), ("sym", "s", "p"), ("time", "p", ""), ("price", "f", ""), ("size", "j", ""),
              ("qty", "i", ""), ("lot", "h", ""), ("px", "e", ""), ("flag", "b", ""), ("cond", "c", ""),
              ("venue", "s", ""), ("oid", "g", ""), ("note", " ", ""), ("dur", "n", ""), ("tod", "t", "")]

# a splayed table (.Q.qp gives 0b) keyed on a q time of day
SPLAY = {
    "time": QVector("t", np.array([9 * 3600_000 + i * 60_000 for i in range(6)], np.int32)),
    "sym": QVector("s", ["A", "B", "A", "B", "A", "B"]),
    "px": QVector("f", np.array([1.5, 2.5, 1.75, 2.25, 1.0, 3.0])),
}
SPLAY_META = [("time", "t", ""), ("sym", "s", ""), ("px", "f", "")]

REF = {
    "sym": QVector("s", list(SYMS), 2),
    "name": [QVector("c", "Apple Inc."), QVector("c", "IBM, \"Big Blue\""), QVector("c", "Microsoft")],
    "lot": QVector("j", np.array([100, 50, NULL_INT["j"]], np.int64)),
    "listed": QVector("d", np.array([days(dt.date(1980, 12, 12)), days(dt.date(1911, 6, 16)),
                                     days(dt.date(1986, 3, 13))], np.int32)),
    # an empty item may be the empty general list () rather than an empty float vector
    "levels": [QVector("f", np.array([1.0, 2.5])), [], QVector("f", np.array([3.25]))],
}
REF_META = [("sym", "s", "u"), ("name", "C", ""), ("lot", "j", ""), ("listed", "d", ""), ("levels", "F", "")]

FUNCTIONS = {
    "vwap": "{[s;d] .risk.adj select vwap:size wavg price by sym from cap_trade where date=d, sym in s}",
    ".risk.adj": "{[t] t}",
    # access control: a custom handler, and kdb+'s own HTTP handler (written in k)
    ".z.pg": "{[x] if[not .z.u in exec user from .perm.allowed; '\"access\"]; value x}",
    ".z.ph": "k){x:uh$[@x;x;*x]}",
}

# a namespaced entitlement table (not in tables[], which lists the root only)
ALLOWED = {
    "user": QVector("s", ["alice", "alice", "desk_b"]),
    "sym": QVector("s", ["AAPL", "IBM", "MSFT"]),
}
ALLOWED_META = [("user", "s", ""), ("sym", "s", "")]
# the process's command line (.z.X) names a -U user file; the fake returns its user names
ARGV = ["q", "hdb.q", "-p", "5010", "-U", "/etc/kdb/users.txt"]
USER_FILE_NAMES = ["alice", "bob", "carol"]


def meta_table(rows):
    return QTable(["c", "t", "f", "a"], [QVector("s", [r[0] for r in rows]), QVector("c", "".join(r[1] for r in rows)),
                                         QVector("s", [""] * len(rows)), QVector("s", [r[2] for r in rows])])


def trade_page(d, lo, hi):
    cols = TRADE[d]
    n = len(cols["sym"].data)
    idx = slice(lo, min(hi, n - 1) + 1)
    rows = max(0, min(hi, n - 1) + 1 - lo)
    out = [QVector("d", np.full(rows, days(d), np.int32))]
    for name, *_ in TRADE_META[1:]:
        c = cols[name]
        if isinstance(c, list):
            out.append(c[idx])
        elif c.t == "c":
            out.append(QVector("c", c.data[idx]))
        else:
            out.append(QVector(c.t, c.data[idx], 0))
    return QTable([m[0] for m in TRADE_META], out)


def ref_page(lo, hi, table=None):
    table = table or REF
    idx = slice(lo, hi + 1)
    out = [c[idx] if isinstance(c, list) else QVector(c.t, c.data[idx]) for c in table.values()]
    return QTable(list(table), out)


# ----------------------------------------------------------- canned results

def canned():
    r = {}
    d1, d2 = DATES[:2]
    n_by_sym = [PER_SYM] * len(SYMS)
    r["select n:count i by sym from cap_trade where date=2026.07.01"] = QTable(
        ["sym", "n"], [QVector("s", SYMS), QVector("j", np.array(n_by_sym, np.int64))])

    def vwap(d, syms):
        c = TRADE[d]
        out = []
        for s in syms:
            m = np.array([x == s for x in c["sym"].data])
            w, x = c["size"].data[m], c["price"].data[m]  # no nulls in either
            out.append(float(np.sum(w * x) / np.sum(w)))
        return QTable(["sym", "vwap"], [QVector("s", syms), QVector("f", np.array(out))])
    r["vwap[`AAPL`MSFT;2026.07.02]"] = vwap(d2, ["AAPL", "MSFT"])

    r["select sym, name, lot, listed from cap_ref"] = QTable(
        ["sym", "name", "lot", "listed"], [REF["sym"], REF["name"], REF["lot"], REF["listed"]])

    c = TRADE[d2]
    m = np.array([x == "IBM" for x in c["sym"].data])
    cols = ["time", "price", "size", "qty", "lot", "flag", "cond"]
    data = []
    for k in cols:
        v = c[k]
        if v.t == "c":
            data.append(QVector("c", "".join(ch for ch, keep in zip(v.data, m) if keep)))
        else:
            data.append(QVector(v.t, v.data[m]))
    r["select time, price, size, qty, lot, flag, cond from cap_trade where date=2026.07.02, sym=`IBM"] = QTable(cols, data)

    # shadow comparison, window 2026-07-02 up to 12:00 (the q placeholders filled by shadow.py)
    r["select n:count i by sym from cap_trade where date=2026.07.02"] = QTable(
        ["sym", "n"], [QVector("s", SYMS), QVector("j", np.array([PER_SYM] * len(SYMS), np.int64))])
    noon = days(d2) * NS_DAY + 12 * 3600 * 10**9
    ns, ps = [], []
    for s in SYMS:
        m = np.array([x == s for x in c["sym"].data]) & (c["time"].data < noon)
        ns.append(int(m.sum()))
        ps.append(float(np.sum(c["price"].data[m])))
    r["select n:count i, px:sum price by sym from cap_trade where date=2026.07.02, "
      "time<2026.07.02D12:00:00.000000000"] = QTable(
        ["sym", "n", "px"], [QVector("s", SYMS), QVector("j", np.array(ns, np.int64)), QVector("f", np.array(ps))])

    a = [i for i, s in enumerate(SPLAY["sym"].data) if s == "A"]
    r["select time, px from cap_splay where sym=`A"] = QTable(
        ["time", "px"], [QVector("t", SPLAY["time"].data[a]), QVector("f", SPLAY["px"].data[a])])

    # a dictionary result (exec ... by): sym -> last price, keys in sorted order (q/ref/exec)
    c1 = TRADE[d1]
    last = {}
    for s, p in zip(c1["sym"].data, c1["price"].data):
        last[s] = p
    ks = sorted(last)
    r["exec last price by sym from select from cap_trade where date=2026.07.01"] = QDict(
        QVector("s", ks), QVector("f", np.array([last[k] for k in ks])))
    return r


def shaped(x):
    """What capture's FN_SHAPED returns: (kind; table), the q rules for the shapes used here."""
    if isinstance(x, QTable):
        return [QAtom("s", "table"), x]
    if isinstance(x, QDict) and isinstance(x.keys, QVector) and isinstance(x.values, QVector):
        return [QAtom("s", "key_value"), QTable(["key", "value"], [x.keys, x.values])]
    return [QAtom("s", "value"), x]


CANNED = canned()


# ------------------------------------------------------------------ answers

def q_date(text):
    y, m, d = map(int, text.split("."))
    return dt.date(y, m, d)


def answer(req):
    if isinstance(req, QVector) and req.t == "c":
        text = req.data.strip()
        if text == "tables[]":
            return QVector("s", ["cap_ref", "cap_splay", "cap_trade"])
        if text == ".Q.pf":
            return QAtom("s", "date")
        if text == ".Q.pv":
            return QVector("d", np.array([days(d) for d in DATES], np.int32))
        if text == "key `":
            return QVector("s", ["q", "Q", "h", "j", "o", "risk"])
        if m := re.fullmatch(r'system "f\s*(\.\w+)?\s*"', text):
            return QVector("s", {None: ["vwap"], ".risk": ["adj"]}.get(m.group(1), []))
        if m := re.fullmatch(r"select from cap_trade where date=(\d{4}\.\d\d\.\d\d), i within \((\d+);(-?\d+)\)", text):
            return trade_page(q_date(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m := re.fullmatch(r"0!select from (cap_ref|cap_splay|\.perm\.allowed) where i within \((\d+);(-?\d+)\)", text):
            table = {"cap_ref": REF, "cap_splay": SPLAY, ".perm.allowed": ALLOWED}[m.group(1)]
            return ref_page(int(m.group(2)), int(m.group(3)), table)
        if text == ".z.X":
            return [QVector("c", s) for s in ARGV]
        raise KeyError(text)
    if isinstance(req, list) and req and isinstance(req[0], QLambda):
        fn, args = req[0].source, req[1:]
        name = args[0].value if args and isinstance(args[0], QAtom) else None
        if fn == "{.Q.qp value x}":  # 1b partitioned, 0b splayed, 0 in memory
            return {"cap_trade": QAtom("b", True), "cap_splay": QAtom("b", False)}.get(name, QAtom("j", 0))
        if fn == "{.Q.cn value x}" and name == "cap_trade":
            return QVector("j", np.array([len(TRADE[d]["sym"].data) for d in DATES], np.int64))
        if fn == "{count value x}" and name in ("cap_ref", "cap_splay", ".perm.allowed"):
            return QAtom("j", len({"cap_ref": REF, "cap_splay": SPLAY, ".perm.allowed": ALLOWED}[name]["sym"].data))
        if fn == "{0!meta x}":
            return meta_table({"cap_trade": TRADE_META, "cap_ref": REF_META, "cap_splay": SPLAY_META,
                               ".perm.allowed": ALLOWED_META}[name])
        if fn.startswith("{f:get x;"):
            return QVector("c", FUNCTIONS[name])  # KeyError for a handler not defined: q signals an error
        if fn.startswith("{`$first each \":\" vs'") and args[0].data == ARGV[-1]:
            return QVector("s", USER_FILE_NAMES)  # names only: passwords never leave kdb+
        if fn.startswith("{r:value x;"):  # capture's FN_SHAPED: (kind; table)
            return shaped(CANNED[args[0].data])
        if fn.startswith("{r:x;"):  # FN_SHAPE_VALUE: a result another user received
            return shaped(args[0])
        if fn.startswith("{p:parse x;"):  # FN_AS_LIST: (`f; evaluated args), or an error
            m = re.fullmatch(r"([.A-Za-z]\w*(?:\.\w+)*)\[(.*)\]", args[0].data.strip())
            if not m:
                raise KeyError("not a call to a named function")
            return [QAtom("s", m.group(1)), [q_value(v) for v in m.group(2).split(";")]]
        if fn.startswith("{last {r:value x;"):  # FN_RESULT: the table only (shadow)
            return shaped(CANNED[args[0].data])[1]
        raise KeyError(f"{fn} {name}")
    if isinstance(req, list) and req and isinstance(req[0], QAtom) and req[0].t == "s":
        # a function call as a list, as an entitled client sends it; .risk is refused,
        # as an entitlement handler refuses it for a trader
        name = req[0].value
        if name.startswith(".risk."):
            raise Refused(f"not permitted: {name}")
        text = f"{name}[" + ";".join(q_literal(v) for v in req[1:]) + "]"
        return CANNED[text]
    raise KeyError(repr(req)[:80])


class Refused(Exception):
    """An error the q process itself signals (an entitlement handler's refusal)."""


def q_value(text):
    """A q literal argument as q's eval returns it: `A`B a symbol vector, `A a symbol,
    a date atom."""
    text = text.strip()
    if text.startswith("`"):
        names = text[1:].split("`")
        return QAtom("s", names[0]) if len(names) == 1 else QVector("s", names)
    return QAtom("d", days(q_date(text)))


def q_literal(v):
    """The inverse of q_value, to look the call up in CANNED."""
    if isinstance(v, QVector) and v.t == "s":
        return "".join("`" + s for s in v.data)
    if isinstance(v, QAtom) and v.t == "s":
        return "`" + v.value
    if isinstance(v, QAtom) and v.t == "d":
        return (dt.date(2000, 1, 1) + dt.timedelta(days=int(v.value))).strftime("%Y.%m.%d")
    raise KeyError(repr(v)[:80])


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        c = s.recv(n - len(buf))
        if not c:
            raise ConnectionError
        buf += c
    return buf


def serve_one(s):
    with s:
        while recv_exact(s, 1) != b"\x00":  # user:password, capability, NUL
            pass
        s.sendall(bytes([3]))
        while True:
            try:
                head = recv_exact(s, 8)
            except ConnectionError:
                return
            msg = head + recv_exact(s, struct.unpack("<i", head[4:8])[0] - 8)
            if msg[2] == 1:
                msg = _uncompress(msg)
            try:
                s.sendall(encode(answer(decode(msg)), msg_type=2))
            except Refused as e:
                s.sendall(encode_error(str(e)))
            except KeyError as e:
                s.sendall(encode_error(f"fake kdb+ has no answer for: {e}"))


def main():
    srv = socket.create_server(("127.0.0.1", 0))
    Path(sys.argv[1]).write_text(str(srv.getsockname()[1]))
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve_one, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
