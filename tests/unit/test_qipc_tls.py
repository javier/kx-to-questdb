"""TLS checks for the kdb+ IPC client, against a local TLS server that
speaks the kdb+ handshake.

The settings follow a q client's (code.kx.com/q/kb/ssl): `tcps://`
addresses; SSL_VERIFY_SERVER YES (chain only, the default), HOSTIP (chain
and host name or IP) or NO; SSL_CA_CERT_FILE; a client certificate for
servers with SSL_VERIFY_CLIENT=YES; KX_-prefixed names first.
Certificates are made with the openssl command as in KX's makeCerts.sh
example on that page, plus one server certificate with an IP address SAN.

Run: uv run --with numpy==2.5.5 python3 tests/unit/test_qipc_tls.py
"""
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "plugin" / "scripts"))
from kdbmig import qipc  # noqa: E402
from kdbmig.qipc import QError, connect, parse_address, tls_context  # noqa: E402

qipc.HANDSHAKE_TIMEOUT = 3  # keep the plain-client-to-TLS-server case short

TLS_VARS = [p + n for n in ("SSL_VERIFY_SERVER", "SSL_CA_CERT_FILE", "SSL_CA_CERT_PATH",
                            "SSL_CERT_FILE", "SSL_KEY_FILE") for p in ("KX_", "")]
# a javakdb-compressed `til 1000`, so TLS and decompression are exercised together
REPLY = bytearray.fromhex(json.loads((HERE / "compressed.json").read_text())["cases"][0]["message"])
REPLY[1] = 2


def openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


def make_certs(d):
    subj = "/C=US/ST=CA/L=Somewhere/O=Someone/CN="
    openssl("genrsa", "-out", "ca-key.pem", "2048", cwd=d)
    openssl("req", "-x509", "-new", "-nodes", "-key", "ca-key.pem", "-sha256", "-days", "2",
            "-out", "ca.pem", "-subj", subj + "TestCA", cwd=d)
    (Path(d) / "ip.ext").write_text("subjectAltName=IP:127.0.0.1\n")
    for name, ext in (("server-ip", "ip.ext"), ("server-cn", None), ("client", None)):
        openssl("genrsa", "-out", f"{name}-key.pem", "2048", cwd=d)
        openssl("req", "-new", "-sha256", "-key", f"{name}-key.pem", "-subj", subj + "Foobar",
                "-out", f"{name}.csr", cwd=d)
        openssl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca-key.pem",
                "-CAcreateserial", "-out", f"{name}.pem", "-days", "2", "-sha256",
                *(["-extfile", ext] if ext else []), cwd=d)
    # a self-signed server certificate, as on a demo box
    openssl("req", "-x509", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", "self-key.pem",
            "-out", "self.pem", "-days", "2", "-subj", subj + "Demo", cwd=d)


def recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        c = s.recv(n - len(buf))
        if not c:
            raise OSError("closed")
        buf += c
    return buf


def server(d, cert, require_client_cert=False):
    """Start a one-connection TLS server on 127.0.0.1; returns its port."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(f"{d}/{cert}.pem", f"{d}/{cert}-key.pem")
    if require_client_cert:
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(f"{d}/ca.pem")
    srv = socket.create_server(("127.0.0.1", 0))

    def serve():
        raw, _ = srv.accept()
        try:
            with ctx.wrap_socket(raw, server_side=True) as s:
                while s.recv(1) not in (b"\x00", b""):
                    pass
                s.sendall(bytes([3]))
                head = recv_exact(s, 8)
                recv_exact(s, int.from_bytes(head[4:8], "little") - 8)
                s.sendall(REPLY)
        except (ssl.SSLError, OSError):
            raw.close()
        finally:
            srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


def attempt(d, cert, env, address="tcps://127.0.0.1:{port}", require_client_cert=False):
    for k in TLS_VARS:
        os.environ.pop(k, None)
    os.environ.update({k: v.format(d=d) for k, v in env.items()})
    port = server(d, cert, require_client_cert)
    try:
        with connect(address.format(port=port), timeout=10) as c:
            x = c.query("til 1000")
            assert x.data.tolist() == list(range(1000))
            return "ok"
    except QError as e:
        return str(e)


def main():
    if not shutil.which("openssl"):
        print("qipc tls: SKIP, no openssl command")
        return
    assert parse_address("db1:5010") == ("db1", 5010, False)
    assert parse_address("tcps://db1:5010") == ("db1", 5010, True)
    assert parse_address(":tcps://db1:5010") == ("db1", 5010, True)
    assert parse_address("`:db1:5010") == ("db1", 5010, False)
    assert parse_address("tcp://db1:5010") == ("db1", 5010, False)
    assert parse_address("5010") == ("localhost", 5010, False)
    for bad in ("tcps://db1:5010:user:pass", "unix://5010", "db1:port"):
        try:
            parse_address(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    try:
        tls_context(verify="maybe")
        raise AssertionError("verify=maybe accepted")
    except ValueError:
        pass

    ca = {"KX_SSL_CA_CERT_FILE": "{d}/ca.pem"}
    client = {"KX_SSL_CERT_FILE": "{d}/client.pem", "KX_SSL_KEY_FILE": "{d}/client-key.pem"}
    cases = [  # (what, server cert, env, expected outcome, extra)
        ("YES with the CA", "server-ip", ca, "ok", {}),
        ("YES with the CA, unprefixed name", "server-ip", {"SSL_CA_CERT_FILE": "{d}/ca.pem"}, "ok", {}),
        ("YES, CA not given (system CAs)", "server-ip", {}, "not trusted", {}),
        ("YES does not check the host name", "server-cn", ca, "ok", {}),
        ("HOSTIP, certificate has IP 127.0.0.1", "server-ip", {**ca, "SSL_VERIFY_SERVER": "HOSTIP"}, "ok", {}),
        ("HOSTIP, certificate has no IP", "server-cn", {**ca, "SSL_VERIFY_SERVER": "HOSTIP"}, "not trusted", {}),
        ("self-signed, YES", "self", {}, "not trusted", {}),
        ("self-signed, NO", "self", {"SSL_VERIFY_SERVER": "NO"}, "ok", {}),
        ("KX_ prefix wins", "self", {"SSL_VERIFY_SERVER": "YES", "KX_SSL_VERIFY_SERVER": "NO"}, "ok", {}),
        ("client certificate required, none given", "server-ip", ca, "client certificate",
         {"require_client_cert": True}),
        ("client certificate required and given", "server-ip", {**ca, **client}, "ok",
         {"require_client_cert": True}),
        ("unprefixed SSL_CERT_FILE is not a client certificate", "server-ip",
         {**ca, "SSL_CERT_FILE": "{d}/client.pem", "SSL_KEY_FILE": "{d}/client-key.pem"}, "client certificate",
         {"require_client_cert": True}),
        ("plain client, TLS-only server", "server-ip", ca, "try tcps://",
         {"address": "127.0.0.1:{port}"}),
    ]
    with tempfile.TemporaryDirectory() as d:
        make_certs(d)
        failed = 0
        for what, cert, env, want, extra in cases:
            got = attempt(d, cert, env, **extra)
            ok = got == "ok" if want == "ok" else (got != "ok" and want in got)
            failed += not ok
            print(f"{'PASS' if ok else 'FAIL'}  {what}: {got if got == 'ok' else got[:110]}")
    for k in TLS_VARS:
        os.environ.pop(k, None)
    assert not failed, f"{failed} TLS case(s) failed"
    print(f"qipc tls: {len(cases)} cases as expected")


if __name__ == "__main__":
    main()
