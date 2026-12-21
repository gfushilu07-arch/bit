"""Exercise the protocol test client against a deterministic, sometimes stalled peer."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

URI = "file:///Workspace/Main.goose"
OTHER = "file:///other"
DIAGNOSTICS = "textDocument/publishDiagnostics"
SLACK = 0.35  # Allow for scheduler latency and process reaping, not another response budget.
MALFORMED = {
    "boolean-id": {"id": True, "result": "not reply 1"},
    "missing-result": {"id": 1},
    "both": {"id": 1, "result": None, "error": {"code": -32601, "message": "unknown"}},
    "bad-uri": {"method": DIAGNOSTICS, "params": {"uri": 12, "diagnostics": []}},
    "boolean-version": {"method": DIAGNOSTICS, "params": {"uri": URI, "diagnostics": [], "version": False}},
    "large-version": {"method": DIAGNOSTICS, "params": {"uri": URI, "diagnostics": [], "version": 2**31}},
    "missing-diagnostics": {"method": DIAGNOSTICS, "params": {"uri": URI}},
}


def peer(case):
    # Even if the outer timeout kills the worker, its child cannot stay alive.
    timer = threading.Timer(12, os._exit, args=(99,))
    timer.daemon = True
    timer.start()
    src, dst = sys.stdin.buffer, sys.stdout.buffer

    def receive():
        length = int(src.readline().split(b":")[1])
        assert src.readline() == b"\r\n"
        return json.loads(src.read(length))

    def emit(slow=False, **fields):
        body = json.dumps(dict(jsonrpc="2.0", **fields), ensure_ascii=False).encode()
        frame = b"Content-Length: %d\r\n\r\n" % len(body) + body
        if slow:
            for i in range(len(frame)):
                dst.write(frame[i:i + 1])
                dst.flush()
                time.sleep(0.001)
        else:
            dst.write(frame)
            dst.flush()

    def diagnostics(uri, message):
        emit(method=DIAGNOSTICS, params={"uri": uri, "diagnostics": [{"message": message}]})

    if case in ("stderr", "exit"):
        sys.stderr.buffer.write(b"x" * (1024 * 1024))
    print("peer-tail", file=sys.stderr, flush=True)
    emit(method="ready", params={})
    rid = receive()["id"]
    if case == "exit":
        sys.exit(7)
    elif case == "truncated":
        # The bytes on their own form valid JSON, but not the promised frame.
        dst.write(b'Content-Length: 100\r\n\r\n{"id":1,"result":123}')
        return
    elif case == "header":
        dst.write(b"Content-Len")
    elif case == "body":
        dst.write(b'Content-Length: 99\r\n\r\n{"id":')
    elif case == "invalid":
        dst.write(b"Content-Length: -1\r\n\r\n")
    elif case in MALFORMED:
        emit(**MALFORMED[case])
    elif case == "noise":
        while True:
            emit(method="noise", params={})
            time.sleep(0.002)
    elif case == "requests":
        # Stop reading stdin. Even an automatic reply can block on a full pipe.
        while True:
            emit(method="refresh", id="s" * 2048, params={})
            time.sleep(0.001)
    elif case == "rejected":
        time.sleep(0.50)
        diagnostics(URI.upper(), "old")
        diagnostics(OTHER, "unrelated")
    elif case in ("pending", "late-accept"):
        diagnostics(URI, "old")
        diagnostics(URI, "new")
        emit(id=rid, result=None)
    elif case == "interleave":
        second = receive()["id"]
        emit(method="note", params=[1])
        emit(method="ping")
        emit(id=second, result="second")
        emit(method="refresh", id="server", params={})
        ack = receive()
        assert ack["id"] == "server" and ack["result"] is None
        diagnostics(URI, "old")
        diagnostics(OTHER, "unrelated")
        emit(method="note", params=[2])
        diagnostics(URI.lower(), "new")
        emit(slow=True, id=rid, result="中文🌱")
        emit(id=receive()["id"], error={"code": -32601, "message": "unknown"})
    elif case == "stuck-exit":
        emit(id=rid, result=None)
        assert receive()["method"] == "exit"
        print("ignoring-exit", file=sys.stderr, flush=True)
    elif case == "late":
        time.sleep(0.60)
        emit(id=rid, result="late")
    elif case == "stderr":
        emit(id=rid, result="stderr")
    else:
        assert case in ("silent", "close")

    dst.flush()
    if case in ("interleave", "late", "stderr"):
        shutdown = receive()
        assert shutdown["method"] == "shutdown"
        emit(id=shutdown["id"], result=None)
        assert receive()["method"] == "exit"
    else:
        # A wait on the peer's output without a deadline would last this long.
        time.sleep(2)


def check(client, case):
    client.notification("ready", timeout=5)  # Exclude interpreter startup from short budgets.
    rid = None if case == "stuck-exit" else client.send("start")
    if case == "close":
        client.close()
        return
    if case == "interleave":
        second = client.send("another")
        assert client.reply(rid, timeout=3) == "中文🌱"
        assert client.requests == ["refresh"]
        assert client.reply(second, timeout=1) == "second"
        assert client.notification("note") == [1]
        assert client.notification("ping") is None
        assert client.diagnostics_for(URI, lambda ds: ds[0]["message"] == "new") == [{"message": "new"}]
        assert client.published[URI.lower()] == [{"message": "new"}]
        assert client.diagnostics_for(OTHER, timeout=1) == [{"message": "unrelated"}]
        assert client.notification("note") == [2]
        assert not client.pending
        error = client.request("unknown", {}, raw=True)
        assert error["error"] == {"code": -32601, "message": "unknown"}
    elif case in ("stderr", "late"):
        assert client.reply(rid, timeout=0.8) == case
    else:
        if case in ("pending", "late-accept"):
            client.reply(rid, timeout=3)  # Both versions are already in pending.

        def accept(ds):
            if case in ("pending", "late-accept") and ds[0]["message"] == "old":
                time.sleep(0.12)  # A late decision cannot accept either queued version.
                return case == "late-accept"
            return ds[0]["message"] == "new"

        budget = 1 if case in MALFORMED else {"rejected": 0.7, "stuck-exit": 0.4}.get(case, 0.10)
        expected = [str(rid)]
        start = time.monotonic()
        try:
            if case == "stuck-exit":
                expected = ["ignoring-exit"]
                client.shutdown(timeout=budget)
            elif case in ("rejected", "pending", "late-accept"):
                expected = [URI, "old"]
                client.diagnostics_for(URI, accept, timeout=budget)
            elif case in ("noise", "silent"):
                expected = ["missing"]
                client.notification("missing", timeout=budget)
            else:
                client.reply(rid, timeout=budget)
        except RuntimeError as error:
            elapsed = time.monotonic() - start
            assert elapsed <= budget + SLACK, (case, elapsed, error)
            if case == "exit":
                expected = ["7"]
            elif case in MALFORMED:
                assert elapsed < budget, (case, error)  # Protocol error, not a timeout.
            elif case in ("truncated", "invalid"):
                expected = []
            else:
                assert elapsed >= budget * 0.9, (case, elapsed, error)
            assert all(part in str(error) for part in [*expected, "peer-tail"]), (case, error)
            return
        raise AssertionError(f"{case}: stalled or broken response accepted")
    client.shutdown(timeout=3)
    assert client.p.returncode == 0


def worker():
    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent / "scripts")]
    from lsp_protocol import Client

    with TemporaryDirectory() as tmp:
        # Client runs [exe, "lsp", case]. Python reads this script as its entry.
        shutil.copyfile(__file__, Path(tmp) / "lsp")
        threads = set(threading.enumerate())
        for case in (*MALFORMED, "silent", "header", "body", "noise", "requests", "rejected",
                     "pending", "late-accept", "exit", "truncated", "invalid", "stderr", "late",
                     "interleave", "interleave", "stuck-exit", "close"):
            client = Client(sys.executable, tmp, case)
            try:
                check(client, case)
                assert client.p.poll() is not None, case
                assert not set(threading.enumerate()) - threads, case
            finally:
                client.close()
                client.close()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        subprocess.run([sys.executable, "-I", __file__, "--worker"], check=True, timeout=40)
        print("LSP deadlines, framing, interleaved responses and cleanup passed")
    elif sys.argv[1] == "--worker":
        worker()
    else:
        peer(sys.argv[1])
