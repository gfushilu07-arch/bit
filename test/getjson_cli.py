"""Run a locked Sunbit HTTPS client against ephemeral Python TLS peers on loopback."""
import argparse
from contextlib import contextmanager
from http.client import parse_headers
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
import threading

from release_target import standalone_environment
from tlsecho_cli import make_certificates

ROOT = Path(__file__).resolve().parents[1]
TARGET = "/value?q=a%20b"
LIMIT = 1024 * 1024
WIRE = LIMIT + 65536
DOC = b'{"meta": {"id":1}, "\\u0069d": 9007199254740993, "ok": true}'
EXPECTED = b"9007199254740993\n"


def fixed(body=DOC, status=b"200 OK", extra=b""):
    return (b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\n" + extra +
            b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)


def chunks(body):
    parts = [body[:1], body[1:14], body[14:]]
    return (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Type: application/json\r\n\r\n"
            + b"".join(b"%x\r\n" % len(p) + p + b"\r\n" for p in parts if p)
            + b"0\r\nX-Result: done\r\n\r\n")


def wait_eof(stream):
    try:
        while stream.recv(4096):
            pass
    except (ssl.SSLEOFError, ConnectionResetError):
        pass


@contextmanager
def peer(certs, wire=b"", mode="normal", *, closed=None, wait_for=None, target=TARGET):
    errors = []
    names = []
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    label = "wrong" if mode == "wrong" else "server"
    ctx.load_cert_chain(certs / (label + ".pem"), certs / (label + ".key"))
    ctx.set_servername_callback(lambda sock, name, sslctx: names.append(name))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(15)
        port = listener.getsockname()[1]

        def serve():
            try:
                raw, _ = listener.accept()
                with raw:
                    raw.settimeout(12)
                    if mode == "handshake":
                        if not raw.recv(1):
                            raise AssertionError("missing TLS handshake")
                        wait_eof(raw)
                        closed.set()
                        return
                    try:
                        channel = ctx.wrap_socket(raw, server_side=True)
                    except (ConnectionError, ssl.SSLError):
                        if mode in ("unknown", "wrong"):
                            return
                        raise
                    with channel:
                        if mode in ("unknown", "wrong"):
                            try:
                                if channel.recv(1):
                                    raise AssertionError("request sent before verification")
                            except (ConnectionError, ssl.SSLError):
                                pass
                            return
                        with channel.makefile("rb") as source:
                            line = source.readline(8192)
                            headers = parse_headers(source)
                        if (line != f"GET {target} HTTP/1.1\r\n".encode()
                                or headers.get_all("Host") != [f"localhost:{port}"]
                                or headers["Accept"] != "application/json"
                                or headers["Accept-Encoding"] != "identity"
                                or headers["Connection"] != "close"):
                            raise AssertionError((line, headers.items()))
                        if wait_for is not None and not wait_for.wait(3):
                            raise AssertionError("first socket still open during retry")
                        if mode in ("headers", "body"):
                            if mode == "body":
                                channel.sendall(fixed()[:-3])
                            wait_eof(channel)
                            closed.set()
                            return
                        if mode == "over":
                            try:
                                channel.sendall(wire)
                                wait_eof(channel)
                            except (ConnectionError, ssl.SSLEOFError):
                                pass
                            return
                        channel.sendall(wire[:7])
                        channel.sendall(wire[7:])
                        if mode != "truncate":
                            channel.unwrap().close()
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            yield str(port)
        finally:
            worker.join(16)
        if worker.is_alive() or errors or (mode != "handshake" and names != ["localhost"]):
            raise AssertionError((mode, worker.is_alive(), names, errors))


def url_dependency(examples):
    lock = json.loads((examples / "getjson/bit.lock").read_bytes())
    return ("url",) if "url" in lock["roots"] else ()


def prepare(examples, backend, work):
    # Replaying a pre-URL archive still uses its original dependencies.
    for name in ("http1", "getjson", *url_dependency(examples)):
        shutil.copytree(examples / name, work / name, ignore=shutil.ignore_patterns("lib", ".bit.lock.guard"))
    shutil.copytree(examples / "tlsecho/tls", work / "tlsecho/tls", ignore=shutil.ignore_patterns(".bit.lock.guard"))
    app = work / "getjson"
    (app / "lib").mkdir()
    shutil.copy2(backend, app / "lib")
    make_certificates(work)
    env = dict(os.environ, SUNBIT_HOME=str(work / "home"))
    for key in ("GOOSE_STDLIB", "GOOSE_TCCLIB", "SUNBIT_CACHE_DIR"):
        env.pop(key, None)
    return app, ["--locked", "--offline", "--project", app / "bit.project"], env


def check_result(cmd, env, work, *, code=0, out=b"", err=b""):
    p = subprocess.run(cmd, env=env, cwd=work, capture_output=True, timeout=20)
    if (p.returncode, p.stdout, p.stderr.replace(b"\r\n", b"\n")) != (code, out, err):
        raise AssertionError((cmd, p.returncode, p.stdout[:256], p.stderr[:512], code, out[:128], err))


def cases():
    yield "normal", fixed(), EXPECTED, ""
    yield "normal", chunks(DOC), EXPECTED, ""
    yield "normal", b"HTTP/1.1 103 Early Hints\r\n\r\n" + chunks(DOC), EXPECTED, ""
    hint = b"HTTP/1.1 103 Early Hints\r\n\r\n"
    yield "normal", hint * 8 + fixed(), EXPECTED, ""
    yield "normal", hint * 9 + fixed(), b"", "too many informational responses"
    yield "normal", hint, b"", "HTTP State.Truncated"
    yield "normal", b'HTTP/1.1 200 OK\r\n\r\n{"id":[1,null]}', b"[1,null]\n", ""
    yield "normal", fixed(b'{"id":"\xe4\xb8\xad\\n"}'), b'"\xe4\xb8\xad\\n"\n', ""
    yield "normal", fixed(b"{}", b"404 Not Found"), b"", "HTTP status 404"
    yield "normal", fixed(b'{"id":7}', b"206 Partial Content",
                          b"Content-Range: bytes 1-8/25\r\n"), b"", "unexpected HTTP partial content"
    yield "normal", fixed(b"", b"302 Found", b"Location: /next\r\n"), b"", "HTTP status 302"
    yield "normal", b"HTTP/1.1 204 No Content\r\n\r\n", b"", "empty response body"
    yield "normal", fixed(b'{"id":1,"a":}'), b"", "invalid JSON object"
    yield "normal", fixed(b'{"other":1}'), b"", "field not found"
    yield "normal", fixed(b'{"id":1,"\\u0069d":2}'), b"", "duplicate field"
    yield "normal", fixed(b'{"id":1}') + b"extra", b"", "trailing HTTP bytes"
    yield "normal", fixed()[:-1], b"", "HTTP State.Truncated"
    yield "normal", chunks(DOC)[:-3], b"", "HTTP State.Truncated"
    yield "normal", fixed(DOC, extra=b"Content-Encoding: gzip\r\n"), b"", "HTTP State.Unsupported"
    yield "normal", fixed(DOC.ljust(LIMIT, b" ")), EXPECTED, ""
    yield "normal", fixed(DOC.ljust(LIMIT + 1, b" ")), b"", "HTTP State.BodyLimit"
    yield "over", fixed().ljust(WIRE + 1, b" "), b"", "response exceeds wire limit"
    yield "truncate", fixed(), b"", "truncated TLS stream"
    yield "wrong", b"", b"", "certificate hostname mismatch"
    yield "unknown", b"", b"", "untrusted certificate chain"


def check(bit, examples, backend, work):
    app, flags, env = prepare(examples, backend, work)
    locks = {p: p.read_bytes() for p in work.rglob("bit.lock")}
    exe = app / ("getjson" + bit.suffix)
    ca = work / "ca.pem"
    subprocess.run([bit, "check", *flags], check=True, env=env, cwd=work, timeout=60)
    for retry in (False, True):
        if retry:
            shutil.copyfile(ROOT / "test/runtime/fixtures/getjson_retry.goose", app / "main.goose")
        for opt in ("-O0", "-O2"):
            subprocess.run([bit, "build", opt, *flags, "-o", exe], check=True, env=env, cwd=work, timeout=120)
            for native in (False, True):
                name = "native" if native else "JIT"
                cmd, runenv = ([exe], standalone_environment()) if native else ([bit, "run", opt, *flags, "--"], env)
                if retry:
                    for mode in ("handshake", "headers", "body"):
                        closed = threading.Event()
                        reason = "handshake" if mode == "handshake" else "read"
                        with peer(work, mode=mode, closed=closed) as p, peer(work, fixed(), wait_for=closed) as q:
                            check_result([*cmd, p, q, ca], runenv, work, out=EXPECTED,
                                         err=f"getjson: {reason} timed out\n".encode())
                    print(opt, name, "three deadlines, closure before retry and same-process recovery passed", flush=True)
                    continue
                backend_flag = "--native" if native else "--jit"
                subprocess.run([bit, "test", backend_flag, opt, *flags], env=env, cwd=work, check=True, timeout=120)
                usage = b"usage: getjson HOST PORT CA.pem /PATH[?QUERY] FIELD [DEADLINE_MS]\n"
                check_result([*cmd, "--help"], runenv, work, out=usage)
                for target, timeout in (("/a b", "5000"), ("/", "0"), ("/", "60001")):
                    check_result([*cmd, "localhost", "1", ca, target, "id", timeout], runenv, work, code=2, err=usage)
                encoded = "/a%2Fb?x=1&x=a%26b+c"
                with peer(work, fixed(), target=encoded) as port:
                    check_result([*cmd, "localhost", port, ca, encoded, "meta", "5000"], runenv, work,
                                 out=b'{"id":1}\n')
                closed = threading.Event()
                with peer(work, mode="body", closed=closed) as port:
                    check_result([*cmd, "localhost", port, ca, TARGET, "id", "1000"], runenv, work,
                                 code=1, err=b"getjson: read timed out\n")
                if not closed.is_set():
                    raise AssertionError("client timed out without closing its connection")
                total = 0
                for mode, wire, out, error in cases():
                    roots = work / "other.pem" if mode == "unknown" else ca
                    with peer(work, wire, mode) as port:
                        check_result([*cmd, "localhost", port, roots, TARGET, "id"], runenv, work,
                                     code=int(bool(error)), out=out, err=f"getjson: {error}\n".encode() if error else b"")
                    total += 1
                print(opt, name, total + 2, "HTTPS cases passed", flush=True)
    if len(locks) != 3 + len(url_dependency(examples)) or any(p.read_bytes() != data for p, data in locks.items()):
        raise AssertionError("expected unchanged locks for getjson and its dependencies")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--backend", type=Path, required=True)
    ap.add_argument("--examples", type=Path, default=ROOT / "examples")
    args = ap.parse_args()
    with TemporaryDirectory(prefix="getjson offline ") as temp:
        check(args.exe.resolve(), args.examples.resolve(), args.backend.resolve(), Path(temp))
