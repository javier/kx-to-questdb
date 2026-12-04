"""Decoder and encoder checks against the byte examples published in KX's
serialization documentation (code.kx.com/q/kb/serialization).

Run: uv run --with numpy==2.5.5 python3 tests/unit/test_qipc.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugin" / "scripts"))
from kdbmig.qipc import QAtom, QDict, QLambda, QOther, QTable, QVector, decode, encode  # noqa: E402

DOC = {  # q expression -> bytes from the documentation page
    "-8!1i": "010000000d000000fa01000000",
    "-8!enlist 1i": "010000001200000006000100000001000000",
    "-8!`byte$til 5": "01000000130000000400050000000001020304",
    "-8!`byte$enlist til 5": "01000000190000000000010000000400050000000001020304",
    "-8!`a`b!2 3i": "0100000021000000630b0002000000610062000600020000000200000003000000",
    "-8!`s#`a`b!2 3i": "01000000210000007f0b0102000000610062000600020000000200000003000000",
    "-8!`a`b!enlist each 2 3i":
        "010000002d000000630b0002000000610062000000020000000600010000000200000006000100000003000000",
    "-8!([]a:enlist 2i;b:enlist 3i)":
        "010000002f0000006200630b0002000000610062000000020000000600010000000200000006000100000003000000",
    "-8!`s#([]a:enlist 2i;b:enlist 3i)":
        "010000002f0000006201630b0002000000610062000000020000000603010000000200000006000100000003000000",
    "-8!([a:enlist 2i]b:enlist 3i)":
        "010000003f000000636200630b00010000006100000001000000060001000000020000006200630b0001000000620000000100000006000100000003000000",
    "-8!{x+y}": "010000001500000064000a00050000007b782b797d",
    "-8!.d.test": "01000000160000006464000a00050000007b782b797d",
}


def b(k):
    return bytes.fromhex(DOC[k])


def main():
    x = decode(b("-8!1i"))
    assert isinstance(x, QAtom) and x.t == "i" and x.value == 1, x
    x = decode(b("-8!enlist 1i"))
    assert isinstance(x, QVector) and x.t == "i" and list(x.data) == [1], x
    x = decode(b("-8!`byte$til 5"))
    assert x.t == "x" and list(x.data) == [0, 1, 2, 3, 4], x
    x = decode(b("-8!`byte$enlist til 5"))
    assert isinstance(x, list) and list(x[0].data) == [0, 1, 2, 3, 4], x
    x = decode(b("-8!`a`b!2 3i"))
    assert isinstance(x, QDict) and x.keys.data == ["a", "b"] and list(x.values.data) == [2, 3] and not x.sorted
    x = decode(b("-8!`s#`a`b!2 3i"))
    assert x.sorted and x.keys.attr == 1
    x = decode(b("-8!`a`b!enlist each 2 3i"))
    assert [list(v.data) for v in x.values] == [[2], [3]]
    x = decode(b("-8!([]a:enlist 2i;b:enlist 3i)"))
    assert isinstance(x, QTable) and x.columns == ["a", "b"] and x.rows == 1
    assert [list(c.data) for c in x.data] == [[2], [3]]
    x = decode(b("-8!`s#([]a:enlist 2i;b:enlist 3i)"))
    assert x.attr == 1 and x.data[0].attr == 3  # `p# on the first column, as documented
    x = decode(b("-8!([a:enlist 2i]b:enlist 3i)"))
    assert isinstance(x, QDict) and isinstance(x.keys, QTable) and isinstance(x.values, QTable)
    assert x.keys.columns == ["a"] and x.values.columns == ["b"]
    x = decode(b("-8!{x+y}"))
    assert isinstance(x, QLambda) and x.context == "" and x.source == "{x+y}", x
    x = decode(b("-8!.d.test"))
    assert x.context == "d" and x.source == "{x+y}", x
    # encoding a lambda reproduces the documented bytes (header differs only in message type)
    enc = encode(QLambda("", "{x+y}"), msg_type=0)
    assert enc == b("-8!{x+y}"), enc.hex()
    enc = encode(QLambda("d", "{x+y}"), msg_type=0)
    assert enc == b("-8!.d.test"), enc.hex()
    # the generic null :: (type 101, one byte 0) is what a call f[] passes as its
    # argument; per-user capture sends such calls as (`f;::), so it must encode
    null = bytes.fromhex("010000000a0000006500")
    x = decode(null)
    assert isinstance(x, QOther) and x.t == 101 and x.items == [0], x
    assert encode(x, msg_type=0) == null, encode(x, msg_type=0).hex()
    call = encode([QAtom("s", ".risk.limits"), x], msg_type=0)
    assert call[8:] == bytes.fromhex("000002000000f52e7269736b2e6c696d6974730065 00".replace(" ", "")), call.hex()
    # every documented example: decode, then encode again, gives the published bytes
    for k in DOC:
        enc = encode(decode(b(k)), msg_type=0)
        assert enc == b(k), (k, enc.hex(), DOC[k])
    print("qipc: all documented examples decode and encode as published")


if __name__ == "__main__":
    main()
