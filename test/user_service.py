"""Drive the real loopback service with a separate HTTP and SQLite client."""
import argparse
from contextlib import closing, contextmanager
import http.client
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import tempfile

from countd_stop import child, line
from user_sessions import make_probe, check_sessions
from logstored_service import run, STOP_EVENT
from release_target import standalone_environment
from user_contract import EXAMPLES, FLAGS, PROJECTS, cases, encode, replay


@contextmanager
def service(cmd, db, env, count, *, trace=False):
    with child([*cmd, db, *(["--trace"] if trace else []), str(count)], db.parent, env, STOP_EVENT) as proc:
        ready = line(proc.stdout)
        assert re.fullmatch(rb"READY [1-9][0-9]*", ready), ready
        yield proc, int(ready.split()[1])
        out, err = proc.communicate(timeout=15)
        fields = out.split()
        assert proc.returncode == 0 and not err and fields[:1] == [b"STOP"], (out, err, proc.returncode)
        accepted, finished, started, reaped, abandoned, clients, workers = map(int, fields[1:])
        assert accepted == finished == count and started == reaped and not abandoned, out
        assert 1 <= clients <= 4 and 0 <= workers <= 2, out


def issue(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body, {"Connection": "close", "Content-Type": "application/json"})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def contention(cmd, db, env):
    with service(cmd, db, env, 5, trace=True) as (proc, port):
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("BEGIN IMMEDIATE")
            peers = []
            try:
                for i in (1, 2):
                    peer = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    peers.append(peer)
                    peer.request("POST", "/users", encode(dict(id=i, name="blocked")),
                                 {"Content-Type": "application/json", "Connection": "close"})
                    assert line(proc.stderr) == (b"START 1" if i == 1 else b"QUEUE 2")
                # The second write waits for the first. Reads and health
                # must make progress even while the write lock is held.
                assert issue(port, "GET", "/health") == (200, b'{"ok":true}')
                assert issue(port, "POST", "/users", encode(dict(id=3, name="full"))) == (503, b'{"error":"busy"}')
                assert issue(port, "GET", "/users/7") == (404, b'{"error":"not_found"}')
                assert line(proc.stderr) == b"START 5"
                assert not con.execute("SELECT * FROM users").fetchall()
                con.rollback()
                assert line(proc.stderr) == b"START 2"
                for peer in peers:
                    response = peer.getresponse()
                    assert response.status == 201, (response.status, response.read())
                    response.read()
                assert con.execute("SELECT id FROM users ORDER BY id").fetchall() == [(1,), (2,)]
            finally:
                for peer in peers:
                    peer.close()


def reuse(cmd, db, env):
    # Trigger an actual statement failure on the writer. Its next request
    # must open a fresh connection. The reader should only open once.
    with child([*cmd, db, "--db-stats", "6"], db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        create = encode(dict(id=17, name="one"))
        assert issue(port, "POST", "/users", create)[0] == 201
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("CREATE TRIGGER fail BEFORE UPDATE ON users BEGIN SELECT RAISE(ABORT,'private'); END")
            update = encode(dict(name="two", version=1))
            assert issue(port, "PUT", "/users/17", update) == (500, b'{"error":"internal"}')
            con.execute("DROP TRIGGER fail")
            assert issue(port, "GET", "/users/17") == (200, encode(dict(id=17, name="one", version=1)))
            assert issue(port, "PUT", "/users/17", update)[0] == 200
            assert issue(port, "GET", "/users/17") == (200, encode(dict(id=17, name="two", version=2)))
            assert issue(port, "DELETE", "/users/17") == (204, b"")
            out, err = proc.communicate(timeout=15)
            assert proc.returncode == 0 and out.startswith(b"STOP 6 6 6 6 0 "), (out, err)
            assert sorted(err.splitlines()) == [b"DB 0 2 4 4 1 2", b"DB 1 1 2 2 0 1"], err
            assert con.execute("SELECT id FROM users WHERE id=17").fetchall() == []


def exercise(cmd, work, env):
    work.mkdir()
    db = work / "用户.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE users(id INTEGER)")
    out = run([*cmd, db, "1"], work, env, code=1)
    assert not out, out
    db.unlink()
    sequence = list(cases())
    after_update = next(i for i, c in enumerate(sequence) if c.method == "PUT" and c.status == 409)
    for part in (sequence[:after_update], sequence[after_update:]):
        with service(cmd, db, env, len(part)) as (_, port):
            replay(port, db, part)
    contention(cmd, db, env)
    reuse(cmd, db, env)
    # A peer may close immediately after handing off the write. Reconcile
    # the result from a fresh process instead of replaying a POST.
    with service(cmd, db, env, 1, trace=True) as (proc, port):
        with socket.create_connection(("127.0.0.1", port), timeout=8) as sock:
            payload = encode(dict(id=9, name="lost"))
            sock.sendall((f"POST /users HTTP/1.1\r\nHost: localhost:{port}\r\nContent-Type: application/json\r\n"
                          f"Content-Length: {len(payload)}\r\n\r\n").encode() + payload)
            assert line(proc.stderr) == b"START 1"
    with service(cmd, db, env, 2) as (_, port):
        assert issue(port, "GET", "/users/9") == (200, encode(dict(id=9, name="lost", version=1)))
        assert issue(port, "HEAD", "/health") == (405, b"")
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT id FROM users ORDER BY id").fetchall() == [(1,), (2,), (9,)]
    db.rename(work / "closed.db")


def check(bit, examples, root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="")
    for name in PROJECTS:
        shutil.copytree(examples / name, root / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    locks = {p: p.read_bytes() for p in root.rglob("bit.lock")}
    project = root / "userd"
    (project / "bit.lock").unlink()
    run([bit, "lock", "--offline"], project, env)
    run([bit, "check", *FLAGS], project, env)
    probe = make_probe(root)
    for opt in ("-O0", "-O2"):
        check_sessions(bit, probe, env, opt)
        exe = root / ("userd" + opt + bit.suffix)
        run([bit, "build", opt, *FLAGS, "-o", exe], project, env, building=True)
        for mode, cmd, settings in (
                ("native", [exe], standalone_environment()),
                ("jit", [bit, "run", opt, *FLAGS, "--project", project / "bit.project", "--"], env)):
            exercise(cmd, root / (mode + opt), settings)
            print(mode, opt, "real CRUD, restart, conflict, full capacity, health and lost reply passed", flush=True)
    assert all(p.read_bytes() == original for p, original in locks.items())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable service assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=EXAMPLES)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sunbit userd ") as tmp:
        check(args.exe.resolve(strict=True), args.examples.resolve(strict=True), Path(tmp).resolve())
