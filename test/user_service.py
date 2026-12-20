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
import time

from countd_stop import child, line
from user_sessions import make_probe, check_sessions
from user_stop import check_stop
from user_ops import exercise_ops, read_events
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


FIRST_GENERATION = r'''
struct Queued {}
fn await_queue() {
    let gate, ok = qget<Queued>(10000);
    assert(ok);
}
thread_fn fail_first(lane: i64) {
    let argv = args();
    if argv[2] == "--label" && argv[3] == "transaction" {
        if lane == 0 { run(Writer {}, lane); } else { run(Reader {}, lane); }
        return;
    }
    if argv[2] == "--label" && argv[3] == "cancel" {
        if lane == 0 { await_queue(); abort("before receive"); }
        run(Reader {}, lane);
        return;
    }
    if lane == 0 && argv[2] == "--label" && argv[3] == "published" {
        // Exit after the queue write but before the progress notification.
        // The connection is closed before aborting this contained thread.
        let m = workpool::receive<Writer, Request>();
        let reply, status = userstore::execute(argv[1], m.data.command);
        assert(status.code == 0 && reply.result == userapi::Result.Created);
        let result = Response { reply: reply, effect: userstore::Effect.Committed };
        assert(qput(workpool::Response<Writer, Response> { tag: Writer {}, ticket: m.ticket, data: result }));
        abort("after publish");
    }
    abort("before receive");
}
'''

BEFORE_COMMIT = r'''
                    if argv[2] == "--label" && argv[3] == "transaction" && m.ticket.id == 1 {
                        write_stderr("IN TRANSACTION\n");
                        await_queue();
                        abort("before commit");
                    }
                    revoked(m.ticket)'''


def replacement_probe(root):
    # Gate the first failure on the second request entering the real FIFO.
    # Keep the restart path, service entry point and package lock intact.
    probe = root / "replacement-probe"
    shutil.copytree(root / "userd", probe)
    worker = probe / "work.goose"
    text = worker.read_text(encoding="utf-8")
    start = "thread_spawn_contained(worker, i)"
    queued = r'write_stderr(str("QUEUE ", id, "\n"));'
    assert text.count(start) == text.count(queued) == text.count("revoked(m.ticket)") == 1
    text = text.replace(queued, queued + " assert(qput(Queued {}));")
    text = text.replace("revoked(m.ticket)", BEFORE_COMMIT)
    worker.write_text(text.replace(start, "thread_spawn_contained(fail_first, i)") + FIRST_GENERATION,
                      encoding="utf-8")
    return probe


def published_before_exit(cmd, db, env):
    # Leave the failed reader idle through shutdown. The service must drain
    # the writer and report the missing worker instead of claiming success.
    log = db.with_suffix(".jsonl")
    args = [*cmd, db, "--label", "published", "--log", log, "--db-stats", "2"]
    with child(args, db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        for key in (93, 94):
            body = encode(dict(id=key, name="fresh"))
            saved = encode(dict(id=key, name="fresh", version=1))
            assert issue(port, "POST", "/users", body) == (201, saved)
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 1 and not out, (out, err)
        assert err.splitlines() == [b"DB 0 1 1 1 0 1", b"userd: database worker failed to drain"], err
    events = read_events(log)
    assert [e["event"] for e in events] == ["ready", "request", "request", "worker_failed"], events
    assert events[-1]["running"] == events[-1]["waiting"] == 0
    assert [(e["id"], e["database"]) for e in events[1:-1]] == [
        (1, "Effect.Committed"), (2, "Effect.Committed")], events
    with closing(sqlite3.connect(db, timeout=0)) as con:
        con.execute("BEGIN EXCLUSIVE")
        assert con.execute("SELECT id,version FROM users ORDER BY id").fetchall() == [(93, 1), (94, 1)]


def cancelled_before_receive(cmd, db, env):
    log = db.with_suffix(".jsonl")
    # The first worker waits for QUEUE 2, so request 1 must expire even with
    # the normal deadline. A shorter global timeout also cuts off the fresh
    # worker's first SQLite write on a slow host.
    args = [*cmd, db, "--label", "cancel", "--trace", "--log", log, "3"]
    with child(args, db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        # The abandoned job still occupies its lane. Queuing the next request
        # releases the failed worker, so its replacement must skip the old job.
        try:
            reply = issue(port, "POST", "/users", encode(dict(id=93, name="old")))
        except (http.client.RemoteDisconnected, ConnectionResetError):
            pass
        else:
            raise AssertionError(reply)
        for key in (94, 95):
            try:
                reply = issue(port, "POST", "/users", encode(dict(id=key, name="fresh")))
            except (ConnectionError, TimeoutError) as exc:
                # child() may terminate a live process during cleanup.
                events = log.read_bytes() if log.exists() else b""
                raise AssertionError(f"user {key} failed, exit before cleanup={proc.poll()}, log={events!r}") from exc
            assert reply == (201, encode(dict(id=key, name="fresh", version=1))), reply
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 0 and out.startswith(b"STOP 3 3 3 3 1 "), (out, err)
        assert err.splitlines() == [b"START 1", b"QUEUE 2", b"START 2", b"START 3"], err
    events = read_events(log)
    assert events[1]["result"] == "timeout" and events[-1]["event"] == "drained", events
    assert [(e["event"], e["id"], e["database"]) for e in events[1:-1]] == [
        ("request", 1, "Effect.Pending"), ("settled", 1, "Effect.Unknown"),
        ("request", 2, "Effect.Committed"), ("request", 3, "Effect.Committed")], events
    with closing(sqlite3.connect(db, timeout=0)) as con:
        assert con.execute("SELECT id FROM users ORDER BY id").fetchall() == [(94,), (95,)]


def aborted_transaction(cmd, db, env, *, timed_out):
    log = db.with_suffix(".jsonl")
    # No connection limit. The service must stop on its own after losing a
    # worker inside a transaction, even with another write waiting.
    args = [*cmd, db, "--label", "transaction", "--trace", "--log", log, "--db-stats"]
    if timed_out:
        args += ["--request-ms", "1000"]
    with child(args, db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as first:
            first.request("POST", "/users", encode(dict(id=96, name="pending")),
                          {"Content-Type": "application/json", "Connection": "close"})
            # The worker can enter the transaction before the executor logs START.
            markers = {line(proc.stderr), line(proc.stderr)}
            assert markers == {b"START 1", b"IN TRANSACTION"}, markers
            with closing(sqlite3.connect(db, timeout=0)) as con:
                try:
                    con.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    assert "locked" in str(exc), exc
                else:
                    raise AssertionError("expected a live SQLite writer before the abort")
            if timed_out:
                # Only retire() is left to observe failure for request 1.
                try:
                    response = first.getresponse()
                except (http.client.RemoteDisconnected, ConnectionResetError):
                    pass
                else:
                    raise AssertionError(response.status)
            try:
                queued = issue(port, "POST", "/users", encode(dict(id=97, name="waiting")))
            except (http.client.RemoteDisconnected, ConnectionResetError):
                pass
            else:
                assert queued == (503, b'{"error":"busy"}'), queued
            if not timed_out:
                response = first.getresponse()
                assert (response.status, response.read()) == (504, b'{"error":"outcome_unknown"}')
        assert line(proc.stderr) == b"QUEUE 2"
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 1 and not out, (out, err)
        assert err.splitlines() == [b"DB 1 0 0 0 0 0", b"userd: database worker failed to drain"], err
    events = read_events(log)
    assert [e["database"] for e in events if e.get("id") == 2] == ["Effect.NotStarted"], events
    original = [e for e in events if e.get("id") == 1]
    if timed_out:
        assert original[0]["result"] == "timeout", events
        assert [(e["event"], e["database"]) for e in original] == [
            ("request", "Effect.Pending"), ("settled", "Effect.Unknown")], events
    else:
        assert [(e["status"], e["database"]) for e in original] == [(504, "Effect.Unknown")], events
    assert events[-1]["event"] == "worker_failed" and events[-1]["running"] == events[-1]["waiting"] == 0, events
    with closing(sqlite3.connect(db, timeout=0)) as con:
        con.execute("BEGIN EXCLUSIVE")
        assert not con.execute("SELECT id FROM users").fetchall()
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def check_replacement(bit, probe, env, opt):
    app = probe.parent / ("replacement" + opt + bit.suffix)
    project = ["--project", probe / "bit.project", *FLAGS]
    lock = probe / "bit.lock"
    original = lock.read_bytes()
    run([bit, "build", opt, *project, "-o", app], probe, env, building=True)
    for mode, cmd, settings in (("native", [app], standalone_environment()),
                                ("jit", [bit, "run", opt, *project, "--"], env)):
        db = probe / (mode + opt + ".db")
        log = db.with_suffix(".jsonl")
        unknown = 504, b'{"error":"outcome_unknown"}'
        saved = encode(dict(id=92, name="fresh", version=1))
        with child([*cmd, db, "--log", log, "--db-stats", "4"], probe, settings, STOP_EVENT) as proc:
            port = int(line(proc.stdout).split()[1])
            assert issue(port, "POST", "/users", encode(dict(id=91, name="old"))) == unknown
            assert issue(port, "POST", "/users", encode(dict(id=92, name="fresh"))) == (201, saved)
            assert issue(port, "GET", "/users/91") == unknown
            assert issue(port, "GET", "/users/92") == (200, saved)
            out, err = proc.communicate(timeout=15)
            assert proc.returncode == 0 and out.startswith(b"STOP 4 4 4 4 0 "), (out, err)
            assert sorted(err.splitlines()) == [b"DB 0 1 1 1 0 1", b"DB 1 1 1 1 0 1"], err
        with closing(sqlite3.connect(db, timeout=0)) as con:
            con.execute("BEGIN EXCLUSIVE")
            assert con.execute("SELECT id,name,version FROM users").fetchall() == [(92, "fresh", 1)]
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        events = read_events(log)
        assert events[0]["event"] == "ready" and events[-1]["event"] == "drained", events
        assert [(e["id"], e["status"], e["database"]) for e in events[1:-1]] == [
            (1, 504, "Effect.Unknown"), (2, 201, "Effect.Committed"),
            (3, 504, "Effect.Unknown"), (4, 200, "Effect.Read")], events
        published_before_exit(cmd, probe / (mode + opt + "-published.db"), settings)
        cancelled_before_receive(cmd, probe / (mode + opt + "-cancel.db"), settings)
        aborted_transaction(cmd, probe / (mode + opt + "-transaction.db"), settings, timed_out=False)
        aborted_transaction(cmd, probe / (mode + opt + "-expired.db"), settings, timed_out=True)
        assert lock.read_bytes() == original
        print(mode, opt, "writer and reader replaced without replaying orphaned requests", flush=True)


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


def rejected_upload(cmd, db, env):
    # Exercise the race between a complete upload and an early rejection.
    upload = next(c for c in cases() if c.status == 413)
    attempts = 16
    with service(cmd, db, env, attempts + 1, trace=True) as (proc, port):
        replay(port, db, [upload] * attempts)
        # A client may also wait after sending only the oversized length.
        # Keep its write side open until STOP to catch an unbounded drain.
        with socket.create_connection(("127.0.0.1", port), timeout=3) as peer:
            deadline = time.monotonic() + 3
            peer.sendall((f"POST /users HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                          "Content-Type: application/json\r\nContent-Length: 4097\r\n\r\n").encode())
            response = http.client.HTTPResponse(peer)
            response.begin()
            assert (response.status, response.read()) == (413, b'{"error":"too_large"}')
            assert response.getheader("Connection") == "close" and peer.recv(1) == b""
            proc.wait(timeout=max(0, deadline - time.monotonic()))
            assert time.monotonic() < deadline, "413 shutdown exceeded the drain budget"


def persistent(cmd, db, env):
    # The process accepts exactly six connections. A hidden reconnect,
    # processing an ambiguous suffix, or failure to reclaim a slot fails it.
    with service(cmd, db, env, 6) as (_, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        previous = None
        try:
            for i, c in enumerate(cases()):
                if c.status == 413:
                    # A framing error deliberately terminates the connection.
                    continue
                headers = {"Content-Type": c.media}
                chunked = c.method in ("POST", "PUT")
                data = [c.data[:1], c.data[1:]] if chunked else None
                conn.request(c.method, c.path, data, headers, encode_chunked=chunked)
                response = conn.getresponse()
                body = response.read()
                assert response.status == c.status and body == c.expected, (i, response.status, body)
                assert conn.sock is not None and (previous is None or previous is conn.sock)
                previous = conn.sock
                if c.status == 204:
                    assert "content-length" not in response.headers and "transfer-encoding" not in response.headers
        finally:
            conn.close()

        addr = ("127.0.0.1", port)
        host = f"Host: localhost:{port}\r\n".encode()
        get = b"GET /health HTTP/1.1\r\n" + host
        chunk = b"POST /users HTTP/1.1\r\n" + host + b"Transfer-Encoding: chunked\r\nContent-Type: application/json\r\n"

        def capture(wire):
            with socket.create_connection(addr, timeout=10) as sock:
                sock.sendall(wire)
                data = bytearray()
                while True:
                    block = sock.recv(4096)
                    if not block:
                        return bytes(data)
                    data.extend(block)

        wire = capture(chunk + b'\r\n1;x=y\r\n{\r\n1\r\n}\r\n0\r\nX-T: ok\r\n\r\n' +
                       get + b"Connection: keep-alive, close\r\n\r\n" + get + b"\r\n")
        parts = wire.split(b"HTTP/1.1 ")[1:]
        assert len(parts) == 2 and parts[0].startswith(b"400 ") and parts[1].startswith(b"200 "), wire
        for part, expected in zip(parts, (b'{"error":"invalid_id"}', b'{"ok":true}')):
            head, body = part.split(b"\r\n\r\n")
            assert body == expected and f"Content-Length: {len(body)}".encode() in head, wire
        bad = capture(chunk + b"Content-Length: 0\r\n\r\n0\r\n\r\n" + get + b"\r\n")
        assert bad.startswith(b"HTTP/1.1 400 ") and bad.count(b"HTTP/1.1") == 1 and b"Connection: close" in bad
        capped = capture((get + b"\r\n") * 17)
        assert capped.count(b"HTTP/1.1 200 ") == 16 and capped.count(b"Connection: close") == 1
        with socket.create_connection(addr, timeout=8) as quiet:
            # Keep the only remaining connection concurrent with this idle
            # one. Its timer must not be inherited by the new connection.
            quiet.sendall(get + b"\r\n")
            response = http.client.HTTPResponse(quiet)
            response.begin()
            assert response.read() == b'{"ok":true}'
            assert issue(port, "GET", "/health") == (200, b'{"ok":true}')
            assert quiet.recv(1) == b""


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
    rejected_upload(cmd, work / "rejected.db", env)
    persistent(cmd, db, env)
    check_stop(cmd, db, env)
    exercise_ops(cmd, work, env)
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
    replacement = replacement_probe(root)
    for opt in ("-O0", "-O2"):
        check_replacement(bit, replacement, env, opt)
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
