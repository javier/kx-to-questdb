"""Minimal QuestDB REST helpers (stdlib only)."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class QdbError(RuntimeError):
    pass


def ident(name: str) -> str:
    """Quote an identifier. q column names can be SQL keywords (order, group,
    value, time), so generated SQL always quotes."""
    return '"' + name.replace('"', '""') + '"'


def literal(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def exec_sql(host: str, query: str, timeout: int = 3600) -> dict:
    url = f"http://{host}/exec?" + urllib.parse.urlencode({"query": query})
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            body = json.load(e)
        except ValueError:
            raise QdbError(f"HTTP {e.code}") from None
    if "error" in body:
        raise QdbError(f"{body['error']}\n  in: {query[:400]}")
    return body


def scalar(host: str, query: str):
    return exec_sql(host, query)["dataset"][0][0]


def export_csv(host: str, query: str, out: Path, timeout: int = 3600) -> float:
    """Stream a query result as CSV through /exp. Returns seconds taken."""
    url = f"http://{host}/exp?" + urllib.parse.urlencode({"query": query})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r, open(out, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            body = json.loads(body).get("error", body)
        except ValueError:
            pass
        raise QdbError(body.strip()[:500]) from None
    return time.perf_counter() - t0


def wait_wal(host: str, table: str) -> None:
    exec_sql(host, f"SELECT wait_wal_table({literal(table)})")
