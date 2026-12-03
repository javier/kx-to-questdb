#!/usr/bin/env python3
"""Turn kdbmig_listen.q logs into the queries to migrate and the clients to move.

  report  read one or more listener logs and write, under --out:
            candidates.jsonl  one line per distinct query shape: literals
                              (dates, times, numbers, symbols, strings) are
                              templated, so the same query with other
                              parameters counts once; a concrete example in
                              queries.jsonl form, how often it ran, by whom,
                              timings and errors
            clients.json      per user and address: sessions, sync and async
                              messages, what they call, and their role
            WORKLOAD.md       both, for people
  select  write the chosen candidates to queries.jsonl (by id, or every
          candidate seen at least --min-count times)

Roles are read from what a client sends (heuristics, stated in the report):
publisher (async calls to an *upd function, as feed handlers call .u.upd),
subscriber (calls .u.sub), query client (sync queries or function calls),
other async. The log never holds published data: kdbmig_listen.q summarises
large arguments as <type count>.

Usage:
  python3 workload.py report --logs listen1.log [listen2.log ...] --out workload
  python3 workload.py select --candidates workload/candidates.jsonl --ids a,b --out queries.jsonl
  python3 workload.py select --candidates workload/candidates.jsonl --min-count 10 --out queries.jsonl
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kdbmig import journal  # noqa: E402

# q literals, longest forms first (code.kx.com/q/basics/datatypes)
LITERALS = [
    ("str", r'"(?:[^"\\]|\\.)*"'),
    ("data", r"<-?\d+ \d+>"),                                   # kdbmig_listen.q's <type count>
    ("sym", r"(?:`[\w.:/]*)+"),
    ("ts", r"\d{4}\.\d\d\.\d\d[DT]\d\d:\d\d(?::\d\d(?:\.\d+)?)?"),
    ("date", r"\d{4}\.\d\d\.\d\d"),
    ("month", r"\d{4}\.\d\dm"),
    ("span", r"-?\d+D\d\d:\d\d(?::\d\d(?:\.\d+)?)?"),
    ("time", r"\d\d:\d\d(?::\d\d(?:\.\d+)?)?"),
    ("bool", r"[01]+b"),
    ("num", r"-?(?:0[NnWw][hijef]?|\d+(?:\.\d*)?(?:e[+-]?\d+)?[hijef]?)(?:\s+-?(?:0[NnWw][hijef]?|\d+(?:\.\d*)?(?:e[+-]?\d+)?[hijef]?))*"),
]
TOKEN = re.compile("|".join(f"(?P<{k}>{p})" for k, p in LITERALS))
IDENT = re.compile(r"[\w.]")


def template(q: str):
    """(template, [(kind, literal), ...]): literals replaced by {p1}, {p2}...
    A number is a literal only where an identifier cannot be: not right
    after a letter, digit, dot or underscore."""
    out, params, i = [], [], 0
    for m in TOKEN.finditer(q):
        kind = m.lastgroup
        if kind not in ("str", "sym", "data") and m.start() > 0 and IDENT.match(q[m.start() - 1]):
            continue
        out.append(q[i:m.start()])
        params.append((kind, m.group()))
        out.append("{p%d}" % len(params))
        i = m.end()
    out.append(q[i:])
    return re.sub(r"\s+", " ", "".join(out)).strip(), params


def call_name(q: str):
    """The function a message calls: name[...] (from kdbmig_listen.q), or a
    q expression that starts with a function name applied to arguments."""
    m = re.match(r"\s*(\.?[A-Za-z][\w.]*)\s*\[", q)
    return m.group(1) if m else None


def read_logs(paths):
    for p in paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def kind_of(ev, name):
    if name and re.search(r"(^|\.)\w*upd$", name) and ev == "ps":
        return "publish"
    if name and re.search(r"(^|\.)sub$", name):
        return "subscribe"
    return "call" if name else "query"


def report(a):
    shapes = {}
    clients = defaultdict(lambda: {"sessions": 0, "sync": 0, "async": 0, "errors": 0, "kinds": Counter(),
                                   "calls": Counter(), "first_seen": None, "last_seen": None})
    n = 0
    for e in read_logs(a.logs):
        ev = e.get("ev")
        key = (e.get("u") or "", e.get("a") or "")  # .z.u and .z.a are the client's during a handler
        if ev == "po":
            clients[key]["sessions"] += 1
            continue
        if ev not in ("pg", "ps"):
            continue
        n += 1
        c = clients[key]
        c["first_seen"] = c["first_seen"] or e["ts"]
        c["last_seen"] = e["ts"]
        c["sync" if ev == "pg" else "async"] += 1
        q = e.get("q") or ""
        name = call_name(q)
        kind = kind_of(ev, name)
        c["kinds"][kind] += 1
        if name:
            c["calls"][name] += 1
        if e.get("err"):
            c["errors"] += 1
        tpl, params = template(q)
        s = shapes.setdefault(tpl, {"template": tpl, "kind": kind, "count": 0, "sync": 0, "async": 0,
                                    "errors": 0, "users": Counter(), "clients": Counter(), "ms": [],
                                    "example": q, "first_seen": e["ts"], "last_seen": e["ts"],
                                    "params": defaultdict(Counter), "error_examples": []})
        s["count"] += 1
        s["sync" if ev == "pg" else "async"] += 1
        s["users"][key[0]] += 1
        s["clients"][f"{key[0]}@{key[1]}"] += 1
        if e.get("ms") is not None:
            s["ms"].append(float(e["ms"]))
        s["last_seen"] = e["ts"]
        if e.get("err"):
            s["errors"] += 1
            if len(s["error_examples"]) < 3:
                s["error_examples"].append(e["err"])
        else:
            s["example"] = q  # the latest example that ran without error
        for i, (k, v) in enumerate(params, 1):
            s["params"][f"p{i}"][f"{k}:{v}"] += 1

    a.out.mkdir(parents=True, exist_ok=True)
    rows, ids = [], Counter()
    for s in sorted(shapes.values(), key=lambda s: -s["count"]):
        base = (call_name(s["example"]) or (re.search(r"\bfrom\s+([\w.]+)", s["example"]) or [None, "q"])[1])
        base = re.sub(r"\W+", "_", base).strip("_") or "q"
        ids[base] += 1
        ms = sorted(s["ms"])
        rows.append({
            "id": f"{base}_{ids[base]}", "q": s["example"], "kind": s["kind"], "template": s["template"],
            "count": s["count"], "sync": s["sync"], "async": s["async"], "errors": s["errors"],
            "users": dict(s["users"]), "clients": dict(s["clients"]),
            "first_seen": s["first_seen"], "last_seen": s["last_seen"],
            "mean_ms": round(sum(ms) / len(ms), 3) if ms else None,
            "p95_ms": round(ms[int(0.95 * (len(ms) - 1))], 3) if ms else None,
            "params": {p: dict(v.most_common(5)) for p, v in s["params"].items()},
            "distinct_params": {p: len(v) for p, v in s["params"].items()},
            "error_examples": s["error_examples"] or None,
            "description": f"{s['kind']} seen {s['count']} times",
        })
    (a.out / "candidates.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    out_clients = []
    for (u, addr), c in sorted(clients.items(), key=lambda kv: -(kv[1]["sync"] + kv[1]["async"])):
        roles = []
        total_async = c["async"] or 1
        if c["kinds"]["publish"] and c["kinds"]["publish"] >= 0.5 * total_async:
            roles.append("publisher")
        if c["kinds"]["subscribe"]:
            roles.append("subscriber")
        if c["kinds"]["query"] or (c["kinds"]["call"] and c["sync"]):
            roles.append("query client")
        if c["async"] - c["kinds"]["publish"] - c["kinds"]["subscribe"] > 0 and "publisher" not in roles:
            roles.append("other async")
        rec = {"user": u, "address": addr, "roles": roles or ["connected only"], "sessions": c["sessions"],
               "sync": c["sync"], "async": c["async"], "errors": c["errors"], "kinds": dict(c["kinds"]),
               "top_calls": dict(c["calls"].most_common(10)), "first_seen": c["first_seen"],
               "last_seen": c["last_seen"]}
        out_clients.append(rec)
        journal.record("discover", "client seen by the listener", subject=f"client:{u or '(no user)'}@{addr}",
                       output={"roles": rec["roles"], "sync": rec["sync"], "async": rec["async"],
                               "top_calls": rec["top_calls"]},
                       note="roles are read from what the client sends; confirm them with the owner",
                       status=", ".join(rec["roles"]))
    (a.out / "clients.json").write_text(json.dumps(out_clients, indent=1) + "\n")
    (a.out / "WORKLOAD.md").write_text(render(rows, out_clients, n, a.logs))
    journal.record("discover", "query shapes from the listener logs", subject="migration:workload",
                   input=[str(p) for p in a.logs],
                   output={"messages": n, "shapes": len(rows), "clients": len(out_clients),
                           "by_kind": dict(Counter(r["kind"] for r in rows))},
                   evidence=journal.file_ref(a.out / "candidates.jsonl"))
    print(f"workload: {n} messages, {len(rows)} query shapes, {len(out_clients)} clients -> {a.out}")


def render(rows, clients, n, logs):
    out = ["# Workload seen by kdbmig_listen.q", "",
           f"{n} messages from {len(logs)} log(s); {len(rows)} distinct shapes (literals templated); "
           f"{len(clients)} clients.", "",
           "## Clients", "",
           "Roles are read from what each client sends: publisher (async calls to an `*upd` function, as feed "
           "handlers call `.u.upd`), subscriber (calls `.u.sub`), query client (sync queries or calls). "
           "Confirm them with the owner of each client.", "",
           "| user | address | roles | sessions | sync | async | errors | top calls |",
           "|---|---|---|---|---|---|---|---|"]
    for c in clients:
        calls = ", ".join(f"`{k}` {v}" for k, v in list(c["top_calls"].items())[:4])
        out.append(f"| {c['user'] or '(none)'} | {c['address']} | {', '.join(c['roles'])} | {c['sessions']} | "
                   f"{c['sync']} | {c['async']} | {c['errors']} | {calls} |")
    out += ["", "## Query shapes", "",
            "Most frequent first. `kind`: query (q text), call (a function), publish, subscribe. Publishes "
            "and subscriptions are listed for the clients, not as queries to translate.", "",
            "| id | kind | count | users | mean ms | p95 ms | errors | example |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        ex = r["q"].replace("|", "\\|")
        ex = ex if len(ex) <= 120 else ex[:117] + "..."
        out.append(f"| {r['id']} | {r['kind']} | {r['count']} | {len(r['users'])} | {r['mean_ms']} | "
                   f"{r['p95_ms']} | {r['errors']} | `{ex}` |")
    return "\n".join(out) + "\n"


def select(a):
    rows = [json.loads(x) for x in a.candidates.read_text().splitlines() if x.strip()]
    ids = set(a.ids.split(",")) if a.ids else None
    keep = [r for r in rows if (ids and r["id"] in ids) or
            (not ids and r["count"] >= a.min_count and r["kind"] in ("query", "call"))]
    if ids and len(keep) != len(ids):
        sys.exit(f"unknown ids: {sorted(ids - {r['id'] for r in keep})}")
    lines = [{"id": r["id"], "q": r["q"], "description": r["description"], "ordered": True} for r in keep]
    a.out.write_text("".join(json.dumps(x) + "\n" for x in lines))
    for r in keep:
        journal.record("discover", "selected for migration", subject=f"query:{r['id']}", input=r["template"],
                       output=r["q"], evidence={"count": r["count"], "users": r["users"]})
    print(f"select: {len(lines)} queries -> {a.out}")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report")
    r.add_argument("--logs", type=Path, nargs="+", required=True)
    r.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("select")
    s.add_argument("--candidates", type=Path, required=True)
    s.add_argument("--ids")
    s.add_argument("--min-count", type=int, default=1)
    s.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    {"report": report, "select": select}[a.cmd](a)


if __name__ == "__main__":
    main()
