"""QuestDB connection settings and REST helpers (stdlib only).

Every script takes `--host`, which is either `host:port` or a QWP connect
string, the same one QuestDB's clients use:

  localhost:9000                                   plain, OSS
  ws::addr=localhost:9000;
  wss::addr=db.example.com:9000;                   TLS (Enterprise)
  wss::addr=db.example.com:9000;tls_roots=ca.pem;  TLS with a private CA
  wss::addr=10.0.0.5:9000;tls_verify=unsafe_off;   self-signed demo box only

Without `--host`, $QDB_CLIENT_CONF is used, else localhost:9000.
Credentials are read from the environment so they stay out of command lines,
shell history and kdbmig.json: QDB_TOKEN (bearer token, the Enterprise
default) or QDB_USERNAME and QDB_PASSWORD. A `token=`, `username=` or
`password=` key in the connect string also works and wins over the
environment.

The same settings drive the REST calls here (http or https on the first
address, Bearer or Basic auth, the same certificate checks) and the QWP
connection in kdbmig.qwp, which the harness and verify_load use to read
results: QWP returns doubles as doubles, where REST JSON and CSV print an
infinite double as null or an empty cell.
"""
import base64
import functools
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ENV_SECRETS = {"token": "QDB_TOKEN", "username": "QDB_USERNAME", "password": "QDB_PASSWORD"}
ALIASES = {"user": "username", "pass": "password"}


class QdbError(RuntimeError):
    pass


def ident(name: str) -> str:
    """Quote an identifier. q column names can be SQL keywords (order, group,
    value, time), so generated SQL always quotes."""
    return '"' + name.replace('"', '""') + '"'


def literal(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


# ---------------------------------------------------------------- connection

def parse_conf(conf: str):
    """Split a connect string into (scheme, [(key, value), ...]). A ';'
    inside a value is written ';;'."""
    if "::" not in conf:
        raise QdbError(f"not a connect string: {conf!r}")
    scheme, rest = conf.split("::", 1)
    pairs, buf, i = [], "", 0
    while i < len(rest):
        ch = rest[i]
        if ch == ";":
            if rest[i + 1:i + 2] == ";":
                buf += ";"
                i += 2
                continue
            if buf:
                k, _, v = buf.partition("=")
                pairs.append((k.strip(), v))
            buf = ""
        else:
            buf += ch
        i += 1
    if buf:
        k, _, v = buf.partition("=")
        pairs.append((k.strip(), v))
    return scheme.strip().lower(), pairs


def build_conf(scheme: str, pairs) -> str:
    return f"{scheme}::" + "".join(f"{k}={v.replace(';', ';;')};" for k, v in pairs)


@dataclass(frozen=True)
class Target:
    conf: str              # QWP connect string, credentials included
    base: str              # REST base URL
    headers: tuple = ()    # REST auth header
    tls_verify: bool = True
    tls_roots: str = ""
    shown: str = field(default="", compare=False)  # conf without secrets, for logs

    def ssl_context(self):
        if not self.base.startswith("https"):
            return None
        if not self.tls_verify:
            return ssl._create_unverified_context()  # noqa: S323 - demo boxes with self-signed certs
        return ssl.create_default_context(cafile=self.tls_roots or None)


@functools.lru_cache(maxsize=None)
def target(spec=None) -> Target:
    if isinstance(spec, Target):
        return spec
    spec = (spec or os.environ.get("QDB_CLIENT_CONF") or "localhost:9000").strip()
    if "::" not in spec:
        spec = f"ws::addr={spec};"
    scheme, pairs = parse_conf(spec)
    if scheme not in ("ws", "wss"):
        raise QdbError(f"connect string scheme must be ws or wss, got {scheme!r}")
    pairs = [(ALIASES.get(k, k), v) for k, v in pairs]
    keys = {k for k, _ in pairs}
    if not keys & {"token", "username", "password"}:
        if os.environ.get(ENV_SECRETS["token"]):
            pairs.append(("token", os.environ[ENV_SECRETS["token"]]))
        elif os.environ.get(ENV_SECRETS["username"]):
            pairs.append(("username", os.environ[ENV_SECRETS["username"]]))
            pairs.append(("password", os.environ.get(ENV_SECRETS["password"], "")))
    d = {}
    for k, v in pairs:
        d.setdefault(k, v)  # first addr wins for REST; QWP sees them all
    if "addr" not in d:
        raise QdbError("connect string has no addr")
    addr = d["addr"].split(",")[0].strip()
    headers = ()
    if d.get("token"):
        headers = (("Authorization", f"Bearer {d['token']}"),)
    elif d.get("username"):
        raw = f"{d['username']}:{d.get('password', '')}".encode()
        headers = (("Authorization", "Basic " + base64.b64encode(raw).decode()),)
    tls_verify = d.get("tls_verify", "on").lower() != "unsafe_off"
    shown = build_conf(scheme, [(k, "***" if k in ("token", "password") else v) for k, v in pairs])
    return Target(conf=build_conf(scheme, pairs),
                  base=("https" if scheme == "wss" else "http") + "://" + addr,
                  headers=headers, tls_verify=tls_verify,
                  tls_roots=d.get("tls_roots", ""), shown=shown)


def _open(host, path: str, params: dict, timeout: int):
    t = target(host)
    req = urllib.request.Request(f"{t.base}{path}?" + urllib.parse.urlencode(params),
                                 headers=dict(t.headers))
    try:
        return urllib.request.urlopen(req, timeout=timeout, context=t.ssl_context())
    except urllib.error.HTTPError:
        raise
    except urllib.error.URLError as e:
        msg = f"cannot reach QuestDB at {t.base}: {e.reason}"
        if "CERTIFICATE_VERIFY_FAILED" in str(e.reason):
            msg += (" (private CA: add tls_roots=/path/ca.pem; self-signed demo"
                    " instance only: tls_verify=unsafe_off)")
        raise QdbError(msg) from None


def _http_error(e: urllib.error.HTTPError) -> QdbError:
    body = e.read().decode(errors="replace")
    try:
        body = json.loads(body).get("error", body)
    except ValueError:
        pass
    return QdbError(f"HTTP {e.code}: {str(body).strip()[:500]}")


# ---------------------------------------------------------------- REST

def exec_sql(host, query: str, timeout: int = 3600, **params) -> dict:
    """Run SQL through /exec and return the JSON body. Infinite doubles come
    back as null: read results through kdbmig.qwp where that matters."""
    try:
        with _open(host, "/exec", {"query": query, **params}, timeout) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:
        raise _http_error(e) from None
    if "error" in body:
        raise QdbError(f"{body['error']}\n  in: {query[:400]}")
    return body


def scalar(host, query: str):
    return exec_sql(host, query)["dataset"][0][0]


def export_csv(host, query: str, out: Path, timeout: int = 3600) -> float:
    """Stream a query result as CSV through /exp. Returns seconds taken.
    Prints infinite doubles as empty cells: the harness uses kdbmig.qwp."""
    t0 = time.perf_counter()
    try:
        with _open(host, "/exp", {"query": query}, timeout) as r, open(out, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
    except urllib.error.HTTPError as e:
        raise _http_error(e) from None
    return time.perf_counter() - t0


def wait_wal(host, table: str, timeout: float = 24 * 3600, poll: float = 1.0) -> None:
    """Wait until QuestDB has applied every WAL transaction committed so far.
    Polls wal_tables() instead of one long `SELECT wait_wal_table(...)`:
    QuestDB cancels a query after 60 s by default (query.timeout), which a
    load of a large table outlasts while it is still being applied."""
    q = (f"SELECT suspended, writerTxn, sequencerTxn, errorMessage FROM wal_tables() "
         f"WHERE name = {literal(table)}")
    t0, target, delay = time.monotonic(), None, 0.05
    while True:
        rows = exec_sql(host, q).get("dataset") or []
        if not rows:
            return  # not a WAL table: nothing to wait for
        suspended, writer, seq, err = rows[0]
        if suspended:
            raise QdbError(f"{table}: WAL apply is suspended: {err}")
        target = seq if target is None else target  # what was committed when the wait began
        if writer >= target:
            return
        if time.monotonic() - t0 > timeout:
            raise QdbError(f"{table}: WAL not applied after {timeout:.0f}s (writer {writer} of {target})")
        time.sleep(delay)
        delay = min(poll, delay * 2)  # quick for small loads, one query a second for long ones
