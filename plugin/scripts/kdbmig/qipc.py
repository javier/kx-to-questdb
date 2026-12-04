"""A small kdb+ IPC client: connect, send a q expression, decode the result.

Written from KX's published protocol documentation:
  code.kx.com/q/basics/ipc        handshake, capability byte, message types,
                                  when kdb+ compresses a message
  code.kx.com/q/kb/serialization  byte layout of atoms, vectors, lists,
                                  dictionaries, tables, keyed tables, lambdas
  code.kx.com/q/basics/datatypes  type numbers, sizes, epochs (2000.01.01)
  code.kx.com/q/interfaces/c-client-for-q
                                  null and infinity bit patterns, error
                                  objects (type -128)
  code.kx.com/q/kb/ssl            TLS: `tcps://` addresses, SSL_VERIFY_SERVER,
                                  SSL_CA_CERT_FILE/PATH, KX_ prefix first
  code.kx.com/q/basics/cmdline    -E: plain, plain and TLS, TLS only
The IPC page names the Java client (KxSystems/javakdb, Apache 2.0) as the
reference for compression; `_uncompress` is an independent Python
implementation of that algorithm (see NOTICE).

Decoded values keep q's raw representation: vectors are QVector(type char,
numpy array of raw values: temporal types as their integer or float counts
from 2000.01.01, nulls as their sentinels), so nothing is lost before the
caller converts to text or Arrow. Only what a migration reads is supported:
atoms, vectors, general lists, dictionaries, tables, keyed tables, lambdas
and the generic null. Messages above 2 GB (capabilities 5 and 6) are not.
"""
import os
import re
import select
import socket
import ssl
import struct
from dataclasses import dataclass, field

import numpy as np

CAPABILITY = 3  # compression, timestamp, timespan, UUID (q/basics/ipc)
HANDSHAKE_TIMEOUT = 30  # seconds for kdb+ to answer the login; queries use the caller's timeout

# type number -> (q type char, numpy dtype or None, size in bytes)
ATOMS = {
    1: ("b", "u1", 1), 2: ("g", None, 16), 4: ("x", "u1", 1), 5: ("h", "i2", 2),
    6: ("i", "i4", 4), 7: ("j", "i8", 8), 8: ("e", "f4", 4), 9: ("f", "f8", 8),
    10: ("c", "S1", 1), 11: ("s", None, 0), 12: ("p", "i8", 8), 13: ("m", "i4", 4),
    14: ("d", "i4", 4), 15: ("z", "f8", 8), 16: ("n", "i8", 8), 17: ("u", "i4", 4),
    18: ("v", "i4", 4), 19: ("t", "i4", 4),
}
CHAR_TYPE = {v[0]: k for k, v in ATOMS.items()}
# null sentinels (q/interfaces/c-client-for-q, "Nulls and infinities")
NULL_INT = {"h": -(2**15), "i": -(2**31), "j": -(2**63), "p": -(2**63), "m": -(2**31),
            "d": -(2**31), "n": -(2**63), "u": -(2**31), "v": -(2**31), "t": -(2**31)}


class QError(RuntimeError):
    """An error signalled by kdb+ (type -128)."""


@dataclass
class QVector:
    t: str            # q type char, as in `meta` (b g x h i j e f c s p m d z n u v t)
    data: object      # numpy array of raw values, or a list (symbols, guids)
    attr: int = 0     # 0 none, 1 s, 2 u, 3 p, 4 g

    def __len__(self):
        return len(self.data)


@dataclass
class QAtom:
    t: str
    value: object


@dataclass
class QDict:
    keys: object
    values: object
    sorted: bool = False


@dataclass
class QTable:
    columns: list
    data: list        # one QVector or list per column
    attr: int = 0

    @property
    def rows(self) -> int:
        return len(self.data[0]) if self.data else 0


@dataclass
class QLambda:
    context: str
    source: str


@dataclass
class QOther:
    """A function value the migration does not need decoded (primitive,
    operator, projection, ...): kept as its type number."""
    t: int
    items: list = field(default_factory=list)


# ------------------------------------------------------------------ decoding

class _Reader:
    def __init__(self, buf: bytes, little: bool):
        self.b = buf
        self.p = 0
        self.e = "<" if little else ">"

    def take(self, n):
        v = self.b[self.p:self.p + n]
        if len(v) != n:
            raise ValueError("truncated IPC message")
        self.p += n
        return v

    def unpack(self, fmt):
        f = self.e + fmt
        v = struct.unpack_from(f, self.b, self.p)
        self.p += struct.calcsize(f)
        return v[0]

    def sym(self):
        end = self.b.index(b"\x00", self.p)
        s = self.b[self.p:end].decode("utf-8", "replace")
        self.p = end + 1
        return s

    def obj(self):
        t = self.unpack("b")
        if t == -128:
            raise QError(self.sym())
        if t < 0:
            return self.atom(-t)
        if 0 < t <= 19 and t != 3:
            return self.vector(t)
        if t == 0:
            attr = self.unpack("B")
            n = self.unpack("i")
            return [self.obj() for _ in range(n)]
        if t == 98:
            attr = self.unpack("B")
            d = self.obj()
            return QTable(columns=list(d.keys.data), data=list(d.values), attr=attr)
        if t in (99, 127):
            k = self.obj()
            v = self.obj()
            return QDict(k, v, sorted=t == 127)
        if t == 100:
            ctx = self.sym()
            src = self.obj()
            return QLambda(ctx, _text(src))
        if 101 <= t <= 103:
            return QOther(t, [self.unpack("B")])
        if t in (104, 105):
            n = self.unpack("i")
            return QOther(t, [self.obj() for _ in range(n)])
        if 106 <= t <= 111:
            return QOther(t, [self.obj()])
        raise ValueError(f"unsupported q type {t} in IPC message")

    def atom(self, t):
        c, dt, size = ATOMS[t]
        if c == "s":
            return QAtom(c, self.sym())
        if c == "g":
            return QAtom(c, _guid(self.take(16)))
        raw = np.frombuffer(self.take(size), dtype=self.e + dt if dt != "S1" else dt)[0]
        return QAtom(c, raw.item() if dt != "S1" else raw.decode("latin-1"))

    def vector(self, t):
        c, dt, size = ATOMS[t]
        attr = self.unpack("B")
        n = self.unpack("i")
        if c == "s":
            return QVector(c, [self.sym() for _ in range(n)], attr)
        if c == "g":
            return QVector(c, [_guid(self.take(16)) for _ in range(n)], attr)
        if c == "c":
            return QVector(c, self.take(n).decode("utf-8", "replace"), attr)
        arr = np.frombuffer(self.take(n * size), dtype=self.e + dt).copy()
        return QVector(c, arr, attr)


def _guid(b: bytes) -> str:
    h = b.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def _text(x) -> str:
    return x.data if isinstance(x, QVector) and x.t == "c" else str(x)


def _uncompress(msg: bytes) -> bytes:
    """Decompress a kdb+ IPC message (header byte 2 == 1). The compressed
    body starts with the uncompressed message length; the output keeps the
    8-byte header slot so offsets match the uncompressed message."""
    little = msg[0] == 1
    total = struct.unpack("<i" if little else ">i", msg[8:12])[0]
    dst = bytearray(total)
    dst[:8] = msg[:8]
    src = 12
    out = 8          # next write position
    hashed = 8       # positions below this are in the lookup table
    table = [0] * 256
    flags = 0
    bit = 0
    while out < total:
        if bit == 0:
            flags = msg[src]
            src += 1
            bit = 1
        if flags & bit:
            ref = table[msg[src]]
            extra = msg[src + 1]
            src += 2
            if ref < 8 or ref >= out - 1 or extra + 2 > total - out:
                raise ValueError("invalid compression back-reference")
            for k in range(extra + 2):  # copy byte by byte: ranges may overlap
                dst[out + k] = dst[ref + k]
            step = extra + 2
        else:
            dst[out] = msg[src]
            src += 1
            step = 1
        # pairs are hashed up to the byte before the write position: after a
        # back-reference only its first byte, after a literal the bytes before it
        end = out + 1 if step > 1 else out
        while hashed < end:
            table[dst[hashed] ^ dst[hashed + 1]] = hashed
            hashed += 1
        out += step
        if step > 1:
            hashed = out
        bit = (bit << 1) & 0xFF
    dst[2] = 0
    struct.pack_into("<i" if little else ">i", dst, 4, total)
    return bytes(dst)


def decode(msg: bytes):
    """Decode one full IPC message (header included)."""
    if msg[2] == 1:
        msg = _uncompress(msg)
    r = _Reader(msg, msg[0] == 1)
    r.p = 8
    return r.obj()


# ------------------------------------------------------------------ encoding

def _guid_bytes(g: str) -> bytes:
    return bytes.fromhex(g.replace("-", ""))


def _enc(x) -> bytes:
    """Serialize x as q/kb/serialization lays it out (little endian)."""
    if isinstance(x, str):            # q string: char vector
        b = x.encode("utf-8")
        return struct.pack("<bBi", 10, 0, len(b)) + b
    if isinstance(x, QAtom):
        t = CHAR_TYPE[x.t]
        if x.t == "s":
            return struct.pack("<b", -t) + x.value.encode("utf-8") + b"\x00"
        if x.t == "g":
            return struct.pack("<b", -t) + _guid_bytes(x.value)
        if x.t == "c":
            return struct.pack("<b", -t) + x.value.encode("latin-1")
        c, dt, size = ATOMS[t]
        return struct.pack("<b", -t) + np.array([x.value], dtype="<" + dt).tobytes()
    if isinstance(x, QVector):
        t = CHAR_TYPE[x.t]
        head = struct.pack("<bBi", t, x.attr, len(x.data))
        if x.t == "s":
            return head + b"".join(s.encode("utf-8") + b"\x00" for s in x.data)
        if x.t == "g":
            return head + b"".join(_guid_bytes(g) for g in x.data)
        if x.t == "c":
            b = x.data.encode("utf-8") if isinstance(x.data, str) else bytes(x.data)
            return struct.pack("<bBi", t, x.attr, len(b)) + b
        c, dt, size = ATOMS[t]
        return head + np.asarray(x.data, dtype="<" + dt).tobytes()
    if isinstance(x, QTable):
        cols = QVector("s", list(x.columns))
        return struct.pack("<bB", 98, x.attr) + struct.pack("<b", 99) + _enc(cols) + _enc(list(x.data))
    if isinstance(x, QDict):
        return struct.pack("<b", 127 if x.sorted else 99) + _enc(x.keys) + _enc(x.values)
    if isinstance(x, QLambda):
        return struct.pack("<b", 100) + x.context.encode() + b"\x00" + _enc(x.source)
    if isinstance(x, (list, tuple)):
        return struct.pack("<bBi", 0, 0, len(x)) + b"".join(_enc(i) for i in x)
    if isinstance(x, QOther) and 101 <= x.t <= 103 and len(x.items) == 1:
        # a primitive as it was received: the generic null :: (101 0) is what f[] passes
        return struct.pack("<bB", x.t, x.items[0])
    raise TypeError(f"cannot send {type(x).__name__} to kdb+")


def encode_error(text: str, msg_type: int = 2) -> bytes:
    """An error message as kdb+ sends it (type -128 and the text)."""
    body = struct.pack("<b", -128) + text.encode("utf-8") + b"\x00"
    return struct.pack("<BBBBi", 1, msg_type, 0, 0, 8 + len(body)) + body


def encode(x, msg_type: int = 1) -> bytes:
    """A little-endian IPC message (1 = sync) holding x."""
    body = _enc(x)
    return struct.pack("<BBBBi", 1, msg_type, 0, 0, 8 + len(body)) + body


# ------------------------------------------------------------------ connection

# TLS settings, read like a q client reads them (code.kx.com/q/kb/ssl):
# KX_SSL_<name> first, then SSL_<name>. SSL_CERT_FILE is read only with the
# KX_ prefix, because OpenSSL and Python also read SSL_CERT_FILE, as a CA
# bundle.
TLS_ENV = ("SSL_VERIFY_SERVER", "SSL_CA_CERT_FILE", "SSL_CA_CERT_PATH", "SSL_CERT_FILE", "SSL_KEY_FILE")


def _tls_env(name: str):
    v = os.environ.get("KX_" + name)
    if not v and name != "SSL_CERT_FILE":
        v = os.environ.get(name)
    return v or None


def tls_context(verify: str = None, ca_file: str = None, ca_path: str = None,
                cert_file: str = None, key_file: str = None) -> ssl.SSLContext:
    """A client TLS context with q's SSL_VERIFY_SERVER semantics:
    YES (default) verifies the certificate chain against SSL_CA_CERT_FILE or
    SSL_CA_CERT_PATH (else the system's trusted CAs); HOSTIP also checks the
    certificate matches the host name or IP connected to; NO checks nothing.
    SSL_CERT_FILE and SSL_KEY_FILE give a client certificate for servers
    that require one (SSL_VERIFY_CLIENT=YES)."""
    verify = (verify or _tls_env("SSL_VERIFY_SERVER") or "YES").upper()
    if verify not in ("YES", "NO", "HOSTIP"):
        raise ValueError(f"SSL_VERIFY_SERVER must be YES, NO or HOSTIP, not {verify!r}")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if verify == "NO":
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx.check_hostname = verify == "HOSTIP"
        ctx.verify_mode = ssl.CERT_REQUIRED
        ca_file = ca_file or _tls_env("SSL_CA_CERT_FILE")
        ca_path = ca_path or _tls_env("SSL_CA_CERT_PATH")
        if ca_file or ca_path:
            ctx.load_verify_locations(cafile=ca_file, capath=ca_path)
        else:
            ctx.load_default_certs()
    cert_file = cert_file or _tls_env("SSL_CERT_FILE")
    if cert_file:
        ctx.load_cert_chain(cert_file, key_file or _tls_env("SSL_KEY_FILE"))
    return ctx


class Connection:
    """A synchronous kdb+ connection. Credentials come from the arguments or
    from KDB_USER / KDB_PASSWORD, so they stay off command lines. With `tls`
    (an SSLContext, see tls_context) the socket is TLS from the first byte,
    as for a q client opening `:tcps://host:port`."""

    def __init__(self, host: str, port: int, user: str = None, password: str = None, timeout: float = 600,
                 tls: ssl.SSLContext = None):
        user = user if user is not None else os.environ.get("KDB_USER", "")
        password = password if password is not None else os.environ.get("KDB_PASSWORD", "")
        self.sock = socket.create_connection((host, port), timeout=timeout)
        if tls is not None:
            try:
                self.sock = tls.wrap_socket(self.sock, server_hostname=host)
            except ssl.SSLCertVerificationError as e:
                self.sock.close()
                raise QError(f"TLS certificate of {host}:{port} not trusted ({e.verify_message}). Set "
                             "KX_SSL_CA_CERT_FILE to the CA that signed it, or for a demo server only, "
                             "SSL_VERIFY_SERVER=NO") from None
            except (ssl.SSLError, ConnectionError) as e:
                self.sock.close()
                raise QError(f"TLS handshake with {host}:{port} failed ({e}). Is kdb+ started with -E 1 "
                             "or -E 2, and does it require a client certificate (KX_SSL_CERT_FILE, "
                             "KX_SSL_KEY_FILE)?") from None
        cred = f"{user}:{password}" if (user or password) else user
        self.sock.settimeout(min(timeout, HANDSHAKE_TIMEOUT))
        try:
            self.sock.sendall(cred.encode("utf-8") + bytes([CAPABILITY, 0]))
            cap = self.sock.recv(1)
        except TimeoutError:
            self.sock.close()
            hint = ("" if tls is not None else
                    f" If kdb+ runs with -E 2 (TLS only), try tcps://{host}:{port}.")
            raise QError(f"no handshake reply from kdb+ at {host}:{port} in {HANDSHAKE_TIMEOUT}s." + hint) from None
        except (ssl.SSLError, ConnectionError) as e:
            cap = b""
            if tls is not None:
                self.sock.close()
                raise QError(f"kdb+ at {host}:{port} dropped the TLS connection ({e}): it may "
                             "require a client certificate (KX_SSL_CERT_FILE, KX_SSL_KEY_FILE)") from None
        self.sock.settimeout(timeout)
        if not cap:
            self.sock.close()
            hint = (" It may require a client certificate (KX_SSL_CERT_FILE, KX_SSL_KEY_FILE)."
                    if tls is not None else
                    f" If kdb+ runs with -E 2 (TLS only), connect with tcps://{host}:{port}.")
            raise QError("kdb+ closed the connection during the handshake: wrong credentials, "
                         "or the server rejects this client." + hint)
        self.capability = cap[0]
        self.pending = []  # async messages received while waiting for a response

    def _recv(self, n: int) -> bytes:
        chunks, got = [], 0
        while got < n:
            c = self.sock.recv(min(n - got, 1 << 20))
            if not c:
                raise ConnectionError("kdb+ closed the connection")
            chunks.append(c)
            got += len(c)
        return b"".join(chunks)

    def query(self, x):
        """Send x (a q expression string, or a list such as (QLambda, args...))
        as a sync message and return the decoded response."""
        self.sock.sendall(encode(x, 1))
        while True:
            head = self._recv(8)
            size = struct.unpack("<i" if head[0] == 1 else ">i", head[4:8])[0]
            msg = head + self._recv(size - 8)
            if head[1] == 2:  # the response
                return decode(msg)
            # an async message that arrived first (a tickerplant pushing upd right
            # after .u.sub): keep it for receive(), in order
            self.pending.append((head[1], decode(msg)))

    def call(self, fn: str, *args):
        """Apply a q lambda given as source text to arguments."""
        return self.query([QLambda("", fn), *args])

    def receive(self, wait: float = None):
        """The next message the server sends (as a tickerplant pushes upd to
        a subscriber): (message type, decoded value), or None if nothing
        arrives within `wait` seconds. A message is read whole once it starts."""
        if self.pending:
            return self.pending.pop(0)
        if wait is not None:
            pending = self.sock.pending() if isinstance(self.sock, ssl.SSLSocket) else 0
            if not pending and not select.select([self.sock], [], [], wait)[0]:
                return None
        head = self._recv(8)
        size = struct.unpack("<i" if head[0] == 1 else ">i", head[4:8])[0]
        msg = head + self._recv(size - 8)
        return head[1], decode(msg)

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def parse_address(spec: str):
    """host:port, port, tcp://host:port or tcps://host:port; q's own forms
    (`:host:port, :tcps://host:port) are accepted too. Returns
    (host, port, tls). Credentials in the address are refused: they belong in
    KDB_USER and KDB_PASSWORD, not on command lines."""
    s = spec.strip().lstrip("`")
    s = s[1:] if s.startswith(":") else s
    tls = False
    m = re.fullmatch(r"(tcps?|unix)://(.*)", s)
    if m:
        if m.group(1) == "unix":
            raise ValueError("unix domain sockets are not supported; use host:port")
        tls, s = m.group(1) == "tcps", m.group(2)
    parts = s.split(":")
    if len(parts) > 2:
        raise ValueError(f"{spec!r}: put credentials in KDB_USER and KDB_PASSWORD, not in the address")
    host, port = (parts[0] or "localhost", parts[1]) if len(parts) == 2 else ("localhost", parts[0])
    if not port.isdigit():
        raise ValueError(f"{spec!r}: expected host:port or tcps://host:port")
    return host, int(port), tls


def connect(spec: str, timeout: float = 600) -> Connection:
    """spec: see parse_address. Credentials from KDB_USER / KDB_PASSWORD;
    for tcps://, TLS settings from the environment (see tls_context)."""
    host, port, tls = parse_address(spec)
    return Connection(host, port, timeout=timeout, tls=tls_context() if tls else None)
