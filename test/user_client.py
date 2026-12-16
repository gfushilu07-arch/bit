"""Cross-check two real Sunbit programs with an independent HTTP peer and SQLite observer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import http.server
import json
import sqlite3
import subprocess
import threading

from countd_stop import child, line
from logstored_service import STOP_EVENT
from release_target import standalone_environment
from user_contract import cases, encode
from user_ops import read_events
from user_service import issue, service


def invoke(cmd, root, env, port, *args, code=0):
    result = subprocess.run([*cmd, str(port), *args], cwd=root, env=env, timeout=30, capture_output=True)
    assert result.returncode == code, (args, result.returncode, result.stdout, result.stderr)
    if code == 3:
        assert b"check get 7" in result.stderr, result
    elif code == 2:
        assert b"usage: userctl" in result.stderr and not result.stdout, result
    else:
        assert not result.stderr, result
    return result.stdout.replace(b"\r\n", b"\n")


def output(status, body):
    return str(status).encode() + (b" " + body if body else b"") + b"\n"


def command(c):
    if c.path == "/health":
        return ["health"]
    if c.method == "GET":
        return ["get", "7"]
    if c.method == "DELETE":
        return ["delete", "7"]
    payload = json.loads(c.data)
    if c.method == "POST":
        return ["create", "7", payload["name"]]
    return ["update", "7", str(payload["version"]), payload["name"]]


def call(ctl, probe, work, port, case):
    cmd, env = ctl
    if case.status in (400, 405, 413, 415):
        # The application intentionally cannot express these four requests.
        # Drive the same HTTP decoder from a disposable Sunbit wire probe.
        request = work / "wire.bin"
        request.write_bytes((f"{case.method} {case.path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                             f"Content-Type: {case.media}\r\nContent-Length: {len(case.data)}\r\n"
                             "Connection: close\r\n\r\n").encode() + case.data)
        actual = invoke([probe], work, standalone_environment(), port, str(request))
    else:
        actual = invoke(cmd, work, env, port, *command(case), code=int(case.status >= 400))
    assert actual == output(case.status, case.expected), (case, actual)


@contextmanager
def reference():
    """Independent scripted peer. It verifies every incoming byte of each JSON payload."""
    class Peer(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 10

        def handle_request(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen.append((self.command, self.path, body, self.headers.get_content_type() if body else None))
            index = len(seen) - 1
            self.close_connection = True
            if index >= len(sequence):
                # Drop a write, then send a semantically incorrect response.
                if index == len(sequence):
                    return
                status, value = 200, b'{"id":8,"name":"wrong","version":1}'
            else:
                c = sequence[index]
                status, value = c.status, c.expected
            self.send_response(status)
            self.send_header("Connection", "close")
            if status != 204:
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(value)))
            self.end_headers()
            self.wfile.write(value)

        do_GET = do_POST = do_PUT = do_DELETE = handle_request

        def log_message(self, *args):
            pass

    seen, sequence = [], list(cases())
    with http.server.HTTPServer(("127.0.0.1", 0), Peer) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=5)
    assert not thread.is_alive()
    expected = [(c.method, c.path, c.data, c.media if c.data else None) for c in sequence]
    assert seen == expected + [expected[6], expected[1]], seen


def independent_peer(ctl, probe, root):
    cmd, env = ctl
    with reference() as port:
        for bad in (["get", "01"], ["update", "7", "0", "none"], ["delete", "7", "extra"]):
            invoke(cmd, root, env, port, *bad, code=2)
        for c in cases():
            call(ctl, probe, root, port, c)
        assert not invoke(cmd, root, env, port, *command(list(cases())[6]), code=3)
        p = subprocess.run([*cmd, str(port), "get", "7"], cwd=root, env=env, timeout=30, capture_output=True)
        assert p.returncode == 1 and not p.stdout and b"invalid response" in p.stderr, p


def together(server, ctl, probe, root):
    db = root / "loopback.sqlite"
    sequence = list(cases())
    split = next(i for i, c in enumerate(sequence) if c.method == "PUT" and c.status == 409)
    for i, part in enumerate([sequence[:split], sequence[split:]]):
        log = root / f"run{i}.jsonl"
        with child([*server[0], db, "--log", log, str(len(part))], root, server[1], STOP_EVENT) as proc:
            port = int(line(proc.stdout).split()[1])
            with closing(sqlite3.connect(db, timeout=3)) as con:
                for c in part:
                    call(ctl, probe, root, port, c)
                    rows = con.execute("SELECT id,name,version FROM users ORDER BY id").fetchall()
                    assert rows == ([c.row] if c.row else []), (c, rows)
                assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            out, err = proc.communicate(timeout=15)
            assert proc.returncode == 0 and not err and out.startswith(f"STOP {len(part)} {len(part)} ".encode()), (out, err)
        events = read_events(log)
        assert [e["status"] for e in events[1:-1]] == [c.status for c in part], events
        assert [e["id"] for e in events[1:-1]] == list(range(1, len(part) + 1))
        for e, c in zip(events[1:-1], part):
            if c.method != "GET":
                assert (e["database"] == "Effect.Committed") == (c.status < 300), e


def concurrent(server, ctl, root):
    db, log = root / "compete.db", root / "compete.jsonl"
    cmd, env = ctl
    with child([*server[0], db, "--trace", "--log", log, "5"], root, server[1], STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        assert invoke(cmd, root, env, port, "create", "7", "v1") == output(201, encode(dict(id=7, name="v1", version=1)))
        assert line(proc.stderr) == b"START 1"
        with closing(sqlite3.connect(db, isolation_level=None)) as conn, ThreadPoolExecutor(2) as pool:
            conn.execute("BEGIN IMMEDIATE")
            try:
                first = pool.submit(invoke, cmd, root, env, port, "update", "7", "1", "first")
                assert line(proc.stderr) == b"START 2"
                second = pool.submit(invoke, cmd, root, env, port, "update", "7", "1", "second", code=1)
                assert line(proc.stderr) == b"QUEUE 3"
                assert invoke(cmd, root, env, port, "ready", code=1) == b'503 {"error":"busy"}\n'
                assert invoke(cmd, root, env, port, "delete", "7", code=1) == b'503 {"error":"busy"}\n'
            finally:
                conn.rollback()
            assert line(proc.stderr) == b"START 3"
            assert first.result() == output(200, encode(dict(id=7, name="first", version=2)))
            assert second.result() == b'409 {"error":"version_conflict"}\n'
            assert conn.execute("SELECT * FROM users").fetchall() == [(7, "first", 2)]
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 0 and out.startswith(b"STOP 5 5 3 3 0 ") and not err, (out, err)
    rows = {e["id"]: e for e in read_events(log) if e["event"] == "request"}
    assert rows[2]["database"] == "Effect.Committed" and rows[2]["status"] == 200
    assert rows[3]["database"] == "Effect.Unchanged" and rows[3]["status"] == 409 and rows[3]["queue_ns"] > 0
    with service(server[0], db, server[1], 1) as (_, port):
        assert issue(port, "GET", "/users/7") == (200, encode(dict(id=7, name="first", version=2)))


def check_pair(server, ctl, probe, work):
    work.mkdir()
    together(server, ctl, probe, work)
    independent_peer(ctl, probe, work)
    print("14 HTTP cases with both peers, restart, exact JSON, logs, lost write and wrong ID passed", flush=True)
