"""Decompression checks against messages compressed by KX's Java client.

compressed.json holds messages that javakdb (KxSystems/javakdb, Apache 2.0)
serialized with compression on, and the SHA-256 of the same values
serialized with compression off. Decompressing each message with
kdbmig.qipc must give exactly those plain bytes, and the decoded values
must be the ones the generator wrote, both when decoded directly and when
received by a Connection from a local socket that replays them as
responses. javakdb_fixtures/GenCompressed.java
regenerates the file.

Run: uv run --with numpy==2.5.5 python3 tests/unit/test_qipc_compressed.py
"""
import hashlib
import json
import socket
import struct
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugin" / "scripts"))
from kdbmig.qipc import Connection, QDict, QTable, QVector, _uncompress, decode, encode  # noqa: E402

SYMS = ["AAPL", "MSFT", "IBM", "GOOG", "AMZN", "ORCL", "INTC"]


def expected_runs():
    out, v = bytearray(), 0
    while len(out) < 6000:
        out += bytes([v % 256]) * (1 + (v * 37) % 600)
        v += 1
    return list(out[:6000])


def check_value(name, x):
    if name == "longs_til_1000":
        assert isinstance(x, QVector) and x.t == "j" and x.data.tolist() == list(range(1000))
    elif name == "longs_zero_1000":
        assert x.t == "j" and x.data.tolist() == [0] * 1000
    elif name == "bytes_runs":
        assert x.t == "x" and x.data.tolist() == expected_runs()
    elif name == "syms_2000":
        assert x.t == "s" and list(x.data) == [SYMS[(i * 3 + i // 7) % 7] for i in range(2000)]
    elif name == "text_3000":
        text = "select last price by sym from trade where date=2026.07.01; " * 60
        assert x.t == "c" and x.data == text[:3000]
    elif name == "floats_600":
        assert x.t == "f" and x.data.tolist() == [i * 0.25 for i in range(600)]
    elif name == "text_words":
        assert x.t == "c" and len(x.data) == 8000
    elif name == "ints_random":
        assert x.t == "i" and len(x.data) == 1500
    elif name == "table_500":
        assert isinstance(x, QTable) and x.columns == ["sym", "price", "size"] and x.rows == 500
        sym, price, size = x.data
        assert list(sym.data) == [SYMS[i % 7] for i in range(500)]
        assert price.data.tolist() == [100 + (i % 50) * 0.01 for i in range(500)]
        assert size.data.tolist() == [100 * (1 + i % 10) for i in range(500)]
    elif name == "mixed_300":
        assert isinstance(x, list) and len(x) == 300
        for i, v in enumerate(x):
            if i % 2 == 0:
                assert v.t == "c" and v.data == f"row {i % 13}", (i, v)
            else:
                assert v.t == "j" and v.value == i % 13, (i, v)
    elif name == "dict_400":
        assert isinstance(x, QDict)
        assert list(x.keys.data) == [f"account_{i:04d}" for i in range(400)]
        assert x.values.data.tolist() == [i * 1000 for i in range(400)]
    else:
        raise AssertionError(f"no value check for {name}")


def replay(cases):
    """Serve the messages as responses from a local socket to the real
    Connection: handshake, framing by the (compressed) length in the header,
    frames arriving in pieces, then decompression and decoding."""
    srv = socket.create_server(("127.0.0.1", 0))

    def serve():
        s, _ = srv.accept()
        with s:
            while not s.recv(1) == b"\x00":  # credentials, capability, NUL
                pass
            s.sendall(bytes([3]))
            for case in cases:
                head = s.recv(8, socket.MSG_WAITALL)
                s.recv(struct.unpack("<i", head[4:8])[0] - 8, socket.MSG_WAITALL)
                msg = bytearray.fromhex(case["message"])
                msg[1] = 2  # response
                for i in range(0, len(msg), 997):  # odd-sized writes
                    s.sendall(msg[i:i + 997])

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    with Connection("127.0.0.1", srv.getsockname()[1], user="", password="", timeout=30) as conn:
        for case in cases:
            check_value(case["name"], conn.query("x"))
    t.join(5)
    srv.close()


def main():
    fixture = json.loads((HERE / "compressed.json").read_text())
    compressed = 0
    for case in fixture["cases"]:
        msg = bytes.fromhex(case["message"])
        assert (msg[2] == 1) == case["compressed"], case["name"]
        if case["compressed"]:
            compressed += 1
            plain = _uncompress(msg)
            assert len(plain) == case["plain_len"], (case["name"], len(plain))
            assert hashlib.sha256(plain).hexdigest() == case["plain_sha256"], case["name"]
        else:
            assert hashlib.sha256(msg).hexdigest() == case["plain_sha256"], case["name"]
        check_value(case["name"], decode(msg))
        # the encoder reproduces javakdb's uncompressed message byte for byte
        enc = encode(decode(msg), msg_type=2)
        assert hashlib.sha256(enc).hexdigest() == case["plain_sha256"], ("encode", case["name"])
    replay(fixture["cases"])
    print(f"qipc: {compressed} javakdb-compressed messages decompress to javakdb's plain bytes; "
          f"{len(fixture['cases'])} values decode as generated, directly and through a Connection "
          f"({fixture['source']})")


if __name__ == "__main__":
    main()
