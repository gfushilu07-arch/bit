"""Signal only the child server, using a private console on Windows."""
import http.client
from contextlib import closing, ExitStack
import sqlite3

from user_contract import encode
from user_ops import read_events
import json
import os
from pathlib import Path
import subprocess
import sys

from countd_stop import child, line, send
from logstored_service import STOP_EVENT


def stop(cmd, db, env):
    with child([*cmd, db], db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", "/health")
            reply = conn.getresponse()
            assert reply.read() == b'{"ok":true}' and conn.sock is not None
            send(proc, STOP_EVENT)
            out, err = proc.communicate(timeout=12)
            assert proc.returncode == 0 and out.split() == b"STOP 1 1 0 0 0 1 0".split() and not err, (out, err)
            try:
                assert not conn.sock.recv(1)
            except ConnectionResetError:
                pass
        finally:
            conn.close()


def stop_locked(cmd, db, env):
    log = db.with_suffix(".stop.jsonl")
    with child([*cmd, db, "--log", log, "--trace"], db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        with closing(sqlite3.connect(db, isolation_level=None)) as con, ExitStack() as stack:
            con.execute("BEGIN IMMEDIATE")

            def client():
                return stack.enter_context(closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)))

            peers = [client(), client()]
            for i, conn in enumerate(peers):
                conn.request("POST", "/users", encode(dict(id=i+30, name="secret")), {"Content-Type": "application/json"})
                assert line(proc.stderr) == (b"START 1" if i == 0 else b"QUEUE 2")
            for path, status in [("/ready", 503), ("/health", 200)]:
                conn = client()
                conn.request("GET", path, headers={"Connection": "close"})
                reply = conn.getresponse()
                assert reply.status == status
                reply.read()
            send(proc, STOP_EVENT)
            assert line(proc.stderr) == b"DRAIN 1" and proc.poll() is None
            for conn in peers:
                try:
                    assert not conn.sock.recv(1)
                except ConnectionResetError:
                    pass
            con.rollback()
            out, err = proc.communicate(timeout=10)
            assert proc.returncode == 0 and out.startswith(b"STOP 4 4 1 1 1 ") and not err, (out, err)
            assert not con.execute("SELECT id FROM users WHERE id >= 30").fetchall()
    events = read_events(log)
    stop_event, = [e for e in events if e["event"] == "stopping"]
    assert stop_event["running"] == stop_event["waiting"] == 1
    requests = {e["id"]: e for e in events if e["event"] == "request"}
    assert len(requests) == 4 and requests[2]["database"] == "Effect.NotStarted", events
    assert requests[1]["result"] == "stopped" and requests[1]["database"] == "Effect.Pending", events
    assert events[-1]["event"] == "drained" and events[-1]["running"] == events[-1]["waiting"] == 0
    late, = [e for e in events if e["event"] == "settled"]
    assert late["id"] == 1 and late["database"] in ("Effect.RolledBack", "Effect.Unchanged"), events


def check_stop(cmd, db, env):
    if os.name != "nt":
        stop(cmd, db, env)
        stop_locked(cmd, db, env)
        return
    args = json.dumps([list(map(str, cmd)), str(db)])
    result = subprocess.run([sys.executable, Path(__file__).resolve(), args], cwd=db.parent, env=env,
                            capture_output=True, timeout=90, creationflags=subprocess.CREATE_NEW_CONSOLE)
    if result.returncode:
        raise AssertionError((result.returncode, result.stdout, result.stderr))


if __name__ == "__main__":
    command, database = json.loads(sys.argv[1])
    stop(command, Path(database), os.environ.copy())
    stop_locked(command, Path(database), os.environ.copy())
