"""Build the CLI, query library and read-only service offline, then drive real loopback clients."""
import argparse
from contextlib import closing, contextmanager, ExitStack
import errno
import http.client
import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import quote

from countd_stop import child, line, send
from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FLAGS = ["--locked", "--offline"]
STOP_EVENT = "break" if os.name == "nt" else "terminate"


def run(command, cwd, env, *, code=0, building=False):
    p = subprocess.run(command, cwd=cwd, env=env, timeout=180, capture_output=True)
    if p.returncode != code or (not code and p.stderr and not building):
        raise AssertionError((command, p.returncode, p.stdout[:500], p.stderr[:1800]))
    return p.stdout.replace(b"\r\n", b"\n")


def wire(port, target="/health", *, host="127.0.0.1", method="GET"):
    return f"{method} {target} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode()


def expect(sock, code=200, body=b"ok\n"):
    # Require one complete response and EOF without a client half-close.
    data = bytearray()
    while part := sock.recv(4096):
        data.extend(part)
        assert len(data) <= 4096
    first, sep, rest = bytes(data).partition(b"\r\n")
    assert sep and first.startswith(f"HTTP/1.1 {code} ".encode()), data[:500]
    fields, sep, payload = rest.partition(b"\r\n\r\n")
    headers = http.client.parse_headers(io.BytesIO(fields + b"\r\n\r\n"))
    assert sep and payload == body, data[:500]
    assert headers.get_all("Connection") == ["close"] and "Transfer-Encoding" not in headers
    assert headers.get_all("Content-Length") == [str(len(body))]
    assert headers.get_all("Allow") == (["GET"] if code == 405 else None)


def closed(sock):
    try:
        assert sock.recv(1) == b""
    except ConnectionResetError:
        pass


class Service:
    def __init__(self, proc):
        self.proc = proc
        marker = line(proc.stdout)
        assert re.fullmatch(rb"READY [1-9][0-9]*", marker), marker
        self.port = int(marker.split()[1])
        self.address = ("127.0.0.1", self.port)
        self.accepted = 0

    def marker(self, expected):
        message = line(self.proc.stderr)
        assert message == expected.encode(), (message, expected)

    def accept(self):
        self.accepted += 1
        self.marker(f"ACCEPT {self.accepted}")

    def connect(self, target=None):
        sock = socket.create_connection(self.address, timeout=10)
        try:
            self.accept()
            if target is not None:
                sock.sendall(wire(self.port, target))
            return sock
        except BaseException:
            sock.close()
            raise

    def request(self, target, code=200, body=b"ok\n"):
        with self.connect(target) as sock:
            expect(sock, code, body)

    def finish(self, jobs, dropped=0):
        out, err = self.proc.communicate(timeout=15)
        expected = f"STOP {self.accepted} {self.accepted} {jobs} {jobs} {dropped}".encode()
        assert (self.proc.returncode, out.splitlines(), err) == (0, [expected], b""), (out, err, expected)


@contextmanager
def serving(command, cwd, env, db, limit=None):
    args = [*command, db, "--trace"]
    if limit is not None:
        args.append(str(limit))
    with child(args, cwd, env, STOP_EVENT) as proc:
        yield Service(proc)


def readiness(command, cwd, env, db):
    # A plain COUNT(*) would accept this database. The filtered query must
    # be usable before READY, without changing or creating the schema.
    wrong = cwd / "wrong-schema.db"
    with closing(sqlite3.connect(wrong)) as con:
        con.execute("CREATE TABLE logstore_events(record TEXT)")
    before = wrong.read_bytes()
    with child([*command, wrong, "1"], cwd, env, STOP_EVENT) as proc:
        assert line(proc.stdout) == b""
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 1 and not out and b"cannot query database" in err, (out, err)
    assert wrong.read_bytes() == before


def finite_listener(command, cwd, env, db):
    # The second reply is a synchronization point. The port must have
    # stopped listening while the first client is still being served.
    with serving(command, cwd, env, db, 2) as s, s.connect() as first, socket.socket() as probe:
        code = None
        if sys.platform == "linux":
            # WSL mirrored networking can complete a loopback connect even
            # after close. Linux REUSEADDR, also used by libuv, permits
            # rebinding with established peers but not an active listener.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(s.address)
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise
            else:
                raise AssertionError("port already reusable before admission ended")
            s.request("/health")
            probe.bind(s.address)
        else:
            # Don't charge Windows' delayed refusal to the first client.
            s.request("/health")
            probe.setblocking(False)
            code = probe.connect_ex(s.address)
        first.sendall(wire(s.port, "/count?level=error"))
        expect(first, 200, b"2\n")
        if code is not None:
            if code in (errno.EINPROGRESS, errno.EWOULDBLOCK):
                _, writable, errors = select.select([], [probe], [probe], 10)
                assert writable or errors, "connection attempt did not complete"
                code = probe.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            assert code == errno.ECONNREFUSED, ("expected closed listener", code)
        s.finish(1)


def parity(command, cwd, env, db, counts):
    bad = [("/count?", 400), ("/count?level=1&level=2", 400), ("/count?other=x", 400),
           ("/count?level=%ff", 400), ("/count?level=%", 400), ("/other", 404)]
    with serving(command, cwd, env, db, len(counts) + len(bad) + 7) as s:
        for target, body in counts.items():
            s.request(target, 200, body)
        for target, code in bad:
            s.request(target, code, b"")
        with s.connect() as sock:
            sock.sendall(wire(s.port, host="example.com"))
            expect(sock, 400, b"")
        with s.connect() as sock:
            sock.sendall(wire(s.port, method="HEAD"))
            expect(sock, 405, b"")
        with s.connect() as sock:
            first = wire(s.port, host="LOCALHOST")
            sock.sendall(first[:-7])
            sock.sendall(first[-7:] + wire(s.port, "/count"))
            expect(sock)
        with s.connect() as sock:
            # No EOF and no extra byte. Reaching the exact budget must be enough.
            head = wire(s.port)[:-2] + b"X: "
            sock.sendall(head.ljust(16384, b"x"))
            expect(sock, 431, b"")
        # A completed request must have closed its read connection. Simulate
        # temporary unavailability between requests, never during a query.
        parked = db.with_suffix(".parked")
        db.rename(parked)
        try:
            s.request("/count", 500, b"")
            s.request("/health")
            assert not db.exists()
        finally:
            parked.rename(db)
        s.request("/count", 200, counts["/count"])
        s.finish(len(counts) + 2)


@contextmanager
def exclusive(db):
    with closing(sqlite3.connect(db, isolation_level=None, timeout=0)) as writer:
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        writer.execute("BEGIN EXCLUSIVE")
        try:
            yield
        finally:
            writer.execute("ROLLBACK")


def contention(command, cwd, env, db):
    with serving(command, cwd, env, db, 8) as s, ExitStack() as clients:
        with exclusive(db):
            old = clients.enter_context(s.connect("/count?level=error"))
            s.marker("BUSY 1")
            s.request("/health")
            assert not select.select([old], [], [], 0)[0], "health missed the blocked query's deadline"
            # The database is still locked. Do not release the writer until
            # the first request has actually timed out and the second is waiting.
            expect(old, 504, b"")
            current = clients.enter_context(s.connect("/count?level=missing"))
            s.marker("BUSY 3")
            s.request("/count", 503, b"")
            s.request("/health")
        expect(current, 200, b"0\n")
        s.marker("DROP 1 200")
        # Use both slots again, then verify that no previous reply is pending.
        with s.connect("/count?level=error") as a, s.connect("/count?level=warn") as b:
            expect(b, 200, b"1\n")
            expect(a, 200, b"2\n")
        s.request("/count?level=error", 200, b"2\n")
        s.finish(5, dropped=1)


def saturation(command, cwd, env, db):
    with serving(command, cwd, env, db, 5) as s, ExitStack() as clients:
        first, second, third, slow = [clients.enter_context(s.connect()) for _ in range(4)]
        slow.sendall(b"GET /health HTTP/1.1\r\n")
        queued = clients.enter_context(socket.create_connection(s.address, timeout=10))
        queued.sendall(wire(s.port))
        queued.settimeout(0.15)
        try:
            queued.recv(1)
            raise AssertionError("accepted more than four clients")
        except socket.timeout:
            pass
        queued.settimeout(10)
        first.sendall(b"GET /")
        first.close()
        s.accept()
        expect(queued)
        second.close()
        third.sendall(wire(s.port))
        expect(third)
        closed(slow)
        s.finish(0)


def stop_locked(command, cwd, env, db):
    with serving(command, cwd, env, db) as s, ExitStack() as clients:
        partial = clients.enter_context(s.connect())
        partial.sendall(b"GET /")
        with exclusive(db):
            blocked = clients.enter_context(s.connect("/count"))
            s.marker("BUSY 2")
            s.request("/health")
            send(s.proc, STOP_EVENT)
            # The executor must close sockets before synchronously joining
            # any cancelled observer's worker. Only then release the writer.
            s.marker("DRAIN 2")
            closed(partial)
            closed(blocked)
        s.marker("DROP 2 200")
        s.finish(1, dropped=1)


def check_stop(command, cwd, env, db):
    if os.name == "nt":
        # Use the same private console arrangement as countd_stop. Only the
        # service's new process group receives CTRL_BREAK_EVENT.
        args = json.dumps([list(map(str, command)), str(db)])
        p = subprocess.run([sys.executable, Path(__file__).resolve(), "--console", args],
                           cwd=cwd, env=env, capture_output=True, timeout=90,
                           creationflags=subprocess.CREATE_NEW_CONSOLE)
        if p.returncode:
            raise AssertionError((p.returncode, p.stdout, p.stderr))
    else:
        stop_locked(command, cwd, env, db)


def sample(cli, logq, work, env):
    db = work / "数据库 file.db"
    src = work / "events.jsonl"
    levels = ["error", "warn", "error", "雪", "", "a+b", "a&b", "%20", "error\0suffix"]
    src.write_bytes(b"{}\n" + b"\n".join(json.dumps({"level": level}).encode() for level in levels))
    assert run([*cli, "import", db, src], work, env) == f"{len(levels) + 1}\n".encode()
    bad = work / "bad.jsonl"
    bad.write_bytes(b'{"level":"error"}\nnot-json\n')
    run([*cli, "import", db, bad], work, env, code=1)
    counts = {}
    for level in (None, "error", "warn", "missing", "雪", "", "a+b", "a&b", "%20"):
        flags = ["--level", level] if level is not None else []
        target = "/count" + ("?level=" + quote(level, safe="") if flags else "")
        want = run([logq, *flags, "--count", src], work, standalone_environment())
        assert run([*cli, "count", db, *flags], work, env) == want
        counts[target] = want
    counts["/count?level=error%00suffix"] = b"1\n"
    counts["/count?level=a+b"] = b"1\n"
    return db, counts


def check(bit, examples, root, target=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(root / "cache"), SUNBIT_CACHE_DIR="", GIT_ALLOW_PROTOCOL="")
    for name in ("logstored", "logstore", "blobput/sqlite", "http1", "http1server", "url", "logq"):
        shutil.copytree(examples / name, root / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    locks = {p: p.read_bytes() for p in root.rglob("bit.lock")}
    for name in ("logstore/store", "logstore", "logstored"):
        project = root / name
        lock = project / "bit.lock"
        lock.unlink()
        run([bit, "lock", "--offline"], project, env)
        assert lock.read_bytes() == locks[lock]
        run([bit, "check", *FLAGS], project, env)
    for name in ("logstore", "logstored"):
        graph = json.loads((root / name / "bit.lock").read_bytes())
        store = next(p for p in graph["packages"] if p["name"] == "logstore")
        assert (root / name / store["path"]).resolve() == root / "logstore/store"
        assert store["requires"] == ["sqlite"]
        assert b"fn logstore::count(" in run([bit, "doc", *FLAGS, "--package", "logstore", "count"], root / name, env)

    def build(name, opt):
        exe = root / (name + opt + bit.suffix)
        run([bit, "build", opt, *FLAGS, "-o", exe], root / name, env, building=True)
        if target:
            check_release_target(exe, target)
        return exe

    def jit(name, opt):
        return [bit, "run", *FLAGS, opt, "--project", root / name / "bit.project", "--"]

    for opt in ("-O0", "-O2"):
        logq = build("logq", opt)
        native_cli = build("logstore", opt)
        native_server = build("logstored", opt)
        for backend, cli, server, settings in (
                ("native", [native_cli], [native_server], standalone_environment()),
                ("jit", jit("logstore", opt), jit("logstored", opt), env)):
            work = root / (backend + opt)
            work.mkdir()
            for name in ("logstore/store", "logstored"):
                report = json.loads(run([bit, "test", "--json", "--" + backend, opt, *FLAGS], root / name, env,
                                        building=True))
                assert report["passed"] and not report["failed"], report
            run([*server, "absent.db", "0"], work, settings, code=2)
            run([*server, "absent.db", "1"], work, settings, code=1)
            assert not (work / "absent.db").exists()
            db, counts = sample(cli, logq, work, settings)
            before = db.read_bytes()
            readiness(server, work, settings, db)
            finite_listener(server, work, settings, db)
            parity(server, work, settings, db, counts)
            contention(server, work, settings, db)
            saturation(server, work, settings, db)
            check_stop(server, work, settings, db)
            with serving(server, work, settings, db, 1) as s:
                s.request("/count?level=error", 200, counts["/count?level=error"])
                s.finish(1)
            with exclusive(db):
                assert db.read_bytes() == before
            print(opt, backend, len(counts), "counts, startup, finite listener, rollback, contention, timeout, overload, stop and restart passed",
                  flush=True)
    assert all(p.read_bytes() == data for p, data in locks.items())
    print(len(locks), "offline locks unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable service assertions")
    if sys.argv[1:2] == ["--console"]:
        command, database = json.loads(sys.argv[2])
        stop_locked(command, Path.cwd(), os.environ, Path(database))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--exe", type=Path, required=True)
        parser.add_argument("--examples", type=Path, default=EXAMPLES)
        parser.add_argument("--target", choices=RELEASE_TARGETS, help="check each rebuilt executable's architecture")
        options = parser.parse_args()
        with tempfile.TemporaryDirectory(prefix="sunbit logstored ") as tmp:
            check(options.exe.resolve(strict=True), options.examples.resolve(strict=True), Path(tmp).resolve(),
                  options.target)
