"""Check configuration validation, redaction and resource accounting outside the service."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import http.client
import json
import re
import sqlite3
import subprocess

from countd_stop import child, line
from logstored_service import STOP_EVENT
from user_contract import encode


def read_events(log):
    data = log.read_bytes()
    assert not any(token in data for token in (b"secret", b"opaque", b"Bearer", b"123456789", b"address="))
    events = [json.loads(row) for row in data.splitlines()]
    for e in events:
        # Sunbit emits up to nine fractional digits. Python 3.10 only
        # accepts three or six, so validate the fraction separately.
        stamp = re.fullmatch(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]{1,9})?Z", e["at"])
        assert stamp, e["at"]
        datetime.fromisoformat(stamp[1])
        if e["event"] == "request":
            assert e["elapsed_ns"] >= e["queue_ns"] >= 0 and e["id"] > 0, e
    return events


def validation(cmd, root, env):
    db, log, config = root / "invalid.db", root / "reserved.jsonl", root / "bad.json"
    log.write_bytes(b"reserved\n")
    for field, settings, args in [
        ("wrong", b'{"wrong":1}', []),
        ("config", b'[', []),
        ("clients", b'{"clients":5}', []),
        ("requests", b'{"requests":1,"requests":2}', []),
        ("idle_ms", b'{"idle_ms":0}', []),
        ("request_ms", b'{"request_ms":false}', []),
        ("connection_ms", b'{}', ["--connection-ms", "-1"]),
        ("log", b'{}', ["--log", log]),
        ("log", b'{"log":"missing/child.jsonl"}', []),
        ("log", b'{"log":"bad\\u0000.jsonl"}', []),
        ("database", b'{}', []),
    ]:
        config.write_bytes(settings)
        path = root if field == "database" else db
        p = subprocess.run([*cmd, path, "--config", config, *args, "1"], env=env, cwd=root,
                           capture_output=True, timeout=30)
        assert p.returncode == 2 and field.encode() in p.stderr and not p.stdout, (field, p.returncode, p.stderr)
        assert not db.exists() and log.read_bytes() == b"reserved\n"


def configured(cmd, root, env):
    db, log, config = root / "ops.db", root / "data.jsonl", root / "good.json"
    tag = '演练"\\\n'
    config.write_bytes(encode(dict(label=tag, clients=4, requests=1, idle_ms=3000,
                                   request_ms=5000, connection_ms=15000, log=str(log))))
    with child([*cmd, db, "--requests", "2", "--config", config, "4"], root, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])

        def pair(i):
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
                ids = []
                for path in ("/users/123456789", "/secret?address=secret"):
                    conn.request("GET", path, headers={"Authorization": "Bearer secret", "X-Request-Id": "secret"})
                    reply = conn.getresponse()
                    assert reply.status in (400, 404, 503)
                    reply.read()
                    ids.append(int(reply.headers["X-Request-Id"]))
                    assert reply.will_close == (len(ids) == 2)
                return ids

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = [i for pair_ids in pool.map(pair, range(4)) for i in pair_ids]
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0 and out.startswith(b"STOP 4 4 ") and not err, (out, err)
    events = read_events(log)
    assert len(events) == 10 and events[0]["event"] == "ready" and events[-1]["event"] == "drained"
    assert all(e["label"] == tag for e in events)
    requests = events[1:-1]
    assert all(e["event"] == "request" and e["result"] == "sent" for e in requests)
    assert sorted(ids) == sorted(e["id"] for e in requests) == list(range(1, 9))
    assert {e["route"] for e in requests} == {"/users/{id}", ""}


def timeout(cmd, root, env, flag):
    db, log = root / "timeout.db", root / (flag[2:] + ".jsonl")
    with child([*cmd, db, flag, "250", "--log", log, "1"], root, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=8)) as conn:
            conn.send(f"POST /users HTTP/1.1\r\nHost: localhost:{port}\r\nContent-Length: 4\r\n\r\nx".encode())
            try:
                assert conn.sock.recv(1) == b""
            except ConnectionResetError:
                pass
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 0 and out.startswith(b"STOP 1 1 0 0 ") and not err, (out, err)
    events = read_events(log)
    assert events[1]["status"] == 0 and events[1]["result"] == "timeout", events


def failed_log(cmd, root, env):
    db, log = root / "failed.db", root / "failed.jsonl"
    with child([*cmd, db, "--log", log, "2"], root, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        log.rename(root / "original.jsonl")
        log.write_bytes(b"replacement")
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
            conn.request("POST", "/users", encode(dict(id=6, name="opaque")), {"Content-Type": "application/json"})
            reply = conn.getresponse()
            assert reply.status == 201
            reply.read()
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 1 and not out and b"log write failed" in err, (out, err)
    assert log.read_bytes() == b"replacement"
    with closing(sqlite3.connect(db, timeout=0)) as con:
        con.execute("BEGIN EXCLUSIVE")
        assert con.execute("SELECT id FROM users").fetchall() == [(6,)]


def exercise_ops(cmd, work, env):
    validation(cmd, work, env)
    configured(cmd, work, env)
    for flag in ("--request-ms", "--connection-ms"):
        timeout(cmd, work, env, flag)
    failed_log(cmd, work, env)
