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
import socket
import struct
from dataclasses import dataclass, field

import numpy as np

CAPABILITY = 3  # compression, timestamp, timespan, UUID (q/basics/ipc)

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

def _enc(x) -> bytes:
    if isinstance(x, str):            # q string: char vector
        b = x.encode("utf-8")
        return struct.pack("<bBi", 10, 0, len(b)) + b
    if isinstance(x, QAtom) and x.t == "s":
        return struct.pack("<b", -11) + x.value.encode("utf-8") + b"\x00"
    if isinstance(x, QAtom):
        c, dt, size = ATOMS[CHAR_TYPE[x.t]]
        return struct.pack("<b", -CHAR_TYPE[x.t]) + np.array([x.value], dtype="<" + dt).tobytes()
    if isinstance(x, QLambda):
        return struct.pack("<b", 100) + x.context.encode() + b"\x00" + _enc(x.source)
    if isinstance(x, (list, tuple)):
        return struct.pack("<bBi", 0, 0, len(x)) + b"".join(_enc(i) for i in x)
    raise TypeError(f"cannot send {type(x).__name__} to kdb+")


def encode(x, msg_type: int = 1) -> bytes:
    """A little-endian IPC message (1 = sync) holding x."""
    body = _enc(x)
    return struct.pack("<BBBBi", 1, msg_type, 0, 0, 8 + len(body)) + body


# ------------------------------------------------------------------ connection

class Connection:
    """A synchronous kdb+ connection. Credentials come from the arguments or
    from KDB_USER / KDB_PASSWORD, so they stay off command lines."""

    def __init__(self, host: str, port: int, user: str = None, password: str = None, timeout: float = 600):
        user = user if user is not None else os.environ.get("KDB_USER", "")
        password = password if password is not None else os.environ.get("KDB_PASSWORD", "")
        self.sock = socket.create_connection((host, port), timeout=timeout)
        cred = f"{user}:{password}" if (user or password) else user
        self.sock.sendall(cred.encode("utf-8") + bytes([CAPABILITY, 0]))
        cap = self.sock.recv(1)
        if not cap:
            self.sock.close()
            raise QError("kdb+ closed the connection during the handshake: wrong credentials, "
                         "or the server rejects this client")
        self.capability = cap[0]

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
            if head[1] == 2:  # response; async messages from the server are skipped
                return decode(msg)

    def call(self, fn: str, *args):
        """Apply a q lambda given as source text to arguments."""
        return self.query([QLambda("", fn), *args])

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def connect(spec: str, timeout: float = 600) -> Connection:
    """spec: host:port (credentials from KDB_USER / KDB_PASSWORD)."""
    host, _, port = spec.rpartition(":")
    return Connection(host or "localhost", int(port), timeout=timeout)
