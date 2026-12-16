"""Exercise independent plaintext and verified TLS clients with real loopback peers."""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading

from getjson_cli import fixed, chunks, peer, make_certificates, wait_eof
from release_target import standalone_environment

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ["--locked", "--offline"]
APP = r'''
import httpclient;
import os;
import std;
import task;
import time;

fn show(reply: httpclient::Reply) {
    print(reply.error, " ", reply.unknown, " ", reply.status, " ", reply.body);
}
fn main() {
    let a = args();
    let base = a[1];
    let mode = a[2];
    if mode == "batch" || mode == "stale" || mode == "broken" || mode == "reconnect" {
        var batch = httpclient::Batch {};
        if mode == "batch" {
            batch.requests.push(httpclient::make(httpclient::Method.Post, str(base, "/users?q=a%20b"), "{\"name\":\"李\"}"));
            batch.requests.push(httpclient::make(httpclient::Method.Put, str(base, "/users/1"), "{}"));
            batch.requests.push(httpclient::make(httpclient::Method.Delete, str(base, "/users/1")));
        } else {
            batch.requests.push(httpclient::make(httpclient::Method.Get, str(base, "/", mode)));
        }
        batch.requests.push(httpclient::make(httpclient::Method.Get, str(base, "/value")));
        match task::run(httpclient::run_until(batch, time::after_ms(4000))) {
            Completed x => {
                print(x.value.error, " ", x.value.replies.len);
                for reply in x.value.replies { show(reply); }
            },
            _ => { abort("batch failed"); },
        }
        return;
    }
    let address = str(base, "/", mode);
    let write = mode == "lost" || mode == "moved";
    let method = if write { httpclient::Method.Post } else { httpclient::Method.Get };
    let req = httpclient::make(method, address, if write { "{}" } else { "" }, "Bearer fixture");
    var policy = httpclient::Policy {};
    if mode != "default" && mode != "no-retry" {
        policy.redirects = 2;
        policy.retries = 1;
    }
    if mode == "budget" {
        // Observe the deadline passed to the transport on retry and redirect.
        var first: i64 = 0;
        let reply = httpclient::follow(req, policy) { r, deadline =>
            if first == 0 { first = deadline.ns; }
            assert(first == deadline.ns);
            httpclient::one(r, deadline)
        };
        show(reply);
        return;
    }
    if mode == "slow" { policy.timeout_ms = 1000; }
    show(httpclient::request(req, policy));
}
'''
SECURE = r'''
import httpclient;
import httpsclient;
import os;
import std;
import tls;

fn main() {
    let a = args();
    var ca: u8[>..] = [];
    assert(read_file(a[2], ca));
    let req = httpclient::make(httpclient::Method.Get, str("https://localhost:", a[1], "/value?q=a%20b"));
    let reply = httpsclient::request(req, ca, httpclient::Policy { timeout_ms: if a.len == 4 { 400 } else { 5000 } });
    print(reply.error, " ", reply.status, " ", reply.body);
    assert(tls::live_sessions() == 0);
}
'''


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def handle_request(self):
        headers = self.headers
        body = self.rfile.read(int(headers.get("Content-Length", 0)))
        self.server.records.append((self.command, self.path, self.client_address[1], headers, body))
        path = self.path
        if path in ("/lost", "/no-retry") or (path in ("/retry", "/budget") and len(self.server.records) == 1):
            self.close_connection = True
            return
        if path == "/later":
            # Hold the second response until the client cancels. The socket
            # timeout only bounds a broken client, it never triggers success.
            self.close_connection = True
            self.connection.settimeout(5)
            wait_eof(self.connection)
            self.server.closed.set()
            return
        if path in ("/stale", "/reconnect", "/eof", "/broken"):
            wire = fixed(b"first", extra=b"Connection: close\r\n" if path == "/reconnect" else b"")
            if path == "/broken":
                wire = wire[:-1]
            if path == "/eof":
                wire = b"HTTP/1.1 200 OK\r\n\r\neof"
            self.close_connection = True
        elif self.command == "DELETE":
            wire = b"HTTP/1.1 204 No Content\r\n\r\n"
        elif self.command == "PUT":
            wire = chunks(b'{"done":true,"version":2}')
        elif path.startswith("/users?"):
            wire = b"HTTP/1.1 103 Early Hints\r\nLink: </x>\r\n\r\n" + fixed(b"ok", b"201 Created")
        elif path in ("/default", "/redirect", "/cross", "/loop", "/moved", "/slow", "/budget",
                      "/chain/1", "/chain/2", "/chain/3"):
            target = b"/value"
            if path == "/cross":
                target = f"http://127.0.0.1:{self.server.other}/value".encode()
            elif path == "/loop":
                target = b"/loop"
            elif path.startswith("/chain/"):
                target = str(int(path[-1]) + 1).encode()
            elif path == "/slow":
                target = b"/later"
            wire = fixed(b"", b"307 Temporary Redirect", b"Location: " + target + b"\r\n")
        elif path == "/hints":
            wire = b"HTTP/1.1 100 Continue\r\n\r\n" * 9 + fixed(b"late")
        else:
            wire = fixed(b"value")
        try:
            self.wfile.write(wire)
        except ConnectionError:
            pass

    do_GET = do_POST = do_PUT = do_DELETE = handle_request


@contextmanager
def reference():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.records = []
        server.closed = threading.Event()
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(5)


def run(args, cwd, env, build=False):
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, timeout=120)
    if p.returncode or (not build and p.stderr):
        raise AssertionError((args, p.returncode, p.stdout[:500], p.stderr[:1800]))
    return p.stdout.replace(b"\r\n", b"\n").splitlines()


def plain(cmd, work, env):
    with reference() as server, reference() as other:
        server.other = other.server_port
        base = f"http://127.0.0.1:{server.server_port}"

        def go(mode, count):
            server.records.clear()
            out = run([*cmd, base, mode], work, env)
            assert len(server.records) == count, (mode, out, server.records)
            for _, _, _, h, _ in server.records:
                assert h.get_all("Host") == [base[7:]] and h["Accept-Encoding"] == "identity"
            return out

        got = go("batch", 4)
        assert got == [b"Error.Ok 4", b"Error.Ok false 201 ok", b'Error.Ok false 200 {"done":true,"version":2}',
                       b"Error.Ok false 204 ", b"Error.Ok false 200 value"], got
        assert len({v[2] for v in server.records}) == 1
        assert [(m, p, b) for m, p, _, _, b in server.records] == [
            ("POST", "/users?q=a%20b", '{"name":"李"}'.encode()), ("PUT", "/users/1", b"{}"),
            ("DELETE", "/users/1", b""), ("GET", "/value", b"")]
        for _, _, _, headers, data in server.records[:2]:
            assert headers.get_all("Content-Type") == ["application/json"]
            assert headers.get_all("Content-Length") == [str(len(data))]
        ok = [b"Error.Ok false 200 value"]
        assert go("redirect", 2) == ok
        assert all(v[3].get("Authorization") == "Bearer fixture" for v in server.records)
        assert go("cross", 1) == ok
        assert len(other.records) == 1 and "Authorization" not in other.records[0][3]
        assert go("default", 1) == go("moved", 1) == [b"Error.Ok false 307 "]
        assert go("loop", 1) == go("chain/1", 3) == [b"Error.Redirect false 0 "]
        assert go("retry", 2) == ok
        assert go("budget", 3) == ok
        assert [r[1] for r in server.records] == ["/budget", "/budget", "/value"]
        assert go("no-retry", 1) == [b"Error.Empty false 0 "]
        assert go("lost", 1) == [b"Error.Empty true 0 "]
        assert go("broken", 1) == [b"Error.Protocol 0"]
        assert go("stale", 1)[0] in (b"Error.Empty 1", b"Error.Read 1", b"Error.Write 1")
        assert go("reconnect", 2)[0] == b"Error.Ok 2" and len({v[2] for v in server.records}) == 2
        assert go("eof", 1) == [b"Error.Ok false 200 eof"]
        assert go("hints", 1) == [b"Error.Protocol false 0 "]
        assert go("slow", 2) == [b"Error.Deadline false 0 "]
        assert [r[1] for r in server.records] == ["/slow", "/later"]
        assert server.closed.wait(5), "redirected HTTP connection still open after deadline"


def secure(cmd, work, env):
    for mode, expected in (("normal", b"Error.Ok 200 ok"), ("wrong", b"Error.Certificate 0 "),
                           ("unknown", b"Error.Certificate 0 "), ("truncate", b"Error.Transport 0 "),
                           ("headers", b"Error.Deadline 0 ")):
        closed = threading.Event()
        ca = work / ("other.pem" if mode == "unknown" else "ca.pem")
        with peer(work, fixed(b"ok"), mode=mode, closed=closed) as port:
            out = run([*cmd, port, ca, *(["slow"] if mode == "headers" else [])], work, env)
            assert out == [expected], (mode, out)
        if mode == "headers":
            assert closed.is_set(), "HTTPS connection still open after deadline"


def check(bit, examples, backend, w):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(w / "cache"), GIT_ALLOW_PROTOCOL="")
    deps = ["http1", "url", "httpclient"]
    for kind in ("plain", "secure"):
        if kind == "secure":
            if not backend:
                break
            deps.extend(["tlsecho/tls", "httpsclient"])
            make_certificates(w)
        for name in deps:
            if not (w / name).exists():
                shutil.copytree(examples / name, w / name, ignore=shutil.ignore_patterns("lib", ".bit.lock.guard"))
        app = w / kind
        app.mkdir()
        if kind == "secure":
            (app / "lib").mkdir()
            shutil.copy2(backend, app / "lib")
        paths = [[Path(k).name, "../" + k] for k in deps]
        (app / "bit.project").write_text('format = 1; name = "client"; entry = "main.goose"; paths = ' +
                                          json.dumps(paths) + ';\n', encoding="utf-8")
        (app / "main.goose").write_text(APP if kind == "plain" else SECURE, encoding="utf-8")
        run([bit, "lock", "--offline"], app, env)
        lock = (app / "bit.lock").read_bytes()
        assert {p["name"] for p in json.loads(lock)["packages"]} == {p[0] for p in paths}
        run([bit, "check", *FLAGS], app, env)
        for opt in ("-O0", "-O2"):
            exe = app / ("probe" + bit.suffix)
            run([bit, "build", opt, *FLAGS, "-o", exe], app, env, True)
            for mode, cmd, settings in (("native", [exe], standalone_environment()),
                                        ("jit", [bit, "run", opt, *FLAGS, "--project", app / "bit.project", "--"], env)):
                if kind == "plain":
                    run([bit, "test", "--" + mode, opt, *FLAGS], w / "httpclient", env, True)
                    plain(cmd, app, settings)
                else:
                    secure(cmd, w, settings)
                print(kind, opt, mode, "passed", flush=True)
        assert (app / "bit.lock").read_bytes() == lock


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=ROOT / "examples")
    parser.add_argument("--backend", type=Path)
    a = parser.parse_args()
    with TemporaryDirectory(prefix="clients ") as temp:
        check(a.exe.resolve(strict=True), a.examples.resolve(), a.backend.resolve() if a.backend else None, Path(temp))
