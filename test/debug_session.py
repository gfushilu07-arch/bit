"""Validate framed debugger transport, stream isolation and bounded process cleanup."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
import time

from debug_artifacts import command, failure, require, setup

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def compile_probe(work):
    sys.path.insert(0, str(ROOT / "scripts"))
    import toolchain as tc
    cc = tc.test_cc("native")
    probe = work / ("probe" + tc.EXE_SUFFIX)
    sources = [HERE / "debug_session.cpp", ROOT / "src/process.cpp", ROOT / "src/progress.cpp"]
    include = ("/I" if cc.style == "msvc" else "-I") + str(ROOT / "third_party/subprocess")
    ok, log = cc.compile(sources, probe, cpp=True, extra=[include])
    if not ok:
        raise AssertionError(log)
    return probe


def build_timeout(bit, work, compiler):
    # Report a version normally, then stall on the actual compile, long past
    # the request deadline. Publish a marker if released after bit returns.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
    app, *_ = setup(bit, work, env)
    # A late syntax error must not mask expiry during preflight. No native
    # tool or lock needs to run for a timeout to be observed.
    entry = app / "main.goose"
    original = entry.read_bytes()
    try:
        entry.write_text("".join(f"fn x_{i}() {{}}\n" for i in range(25000)) + "fn broken(\n")
        p = subprocess.run(command(bit)[:-1] + ["1"], cwd=app, env=env, capture_output=True, timeout=5)
        failure(p.stdout, p.returncode, "timeout")
        require(b"expected identifier" not in p.stderr, p.stderr[:200])
        print(f"preflight timeout 1 ms, driver {json.loads(p.stdout)['elapsed_ms']} ms")
    finally:
        entry.write_bytes(original)
    env.update(GOOSE_CC=str(compiler), SUNBIT_FIXTURE_CC=str(work))
    start = time.monotonic()
    try:
        p = subprocess.run(command(bit)[:-1] + ["1500"], cwd=app, env=env, capture_output=True, timeout=9)
        elapsed = round((time.monotonic() - start) * 1000)
    finally:
        (work / "release").touch()
    require((work / "started").exists(), (p.stdout, p.stderr))
    require(1500 <= elapsed <= 4000, ("compiler deadline", elapsed, p.stdout))
    failure(p.stdout, p.returncode, "timeout")
    require(1500 <= json.loads(p.stdout)["elapsed_ms"] <= elapsed + 1, p.stdout)
    time.sleep(.2)
    require(not (work / "survived").exists(), "compiler still running")
    require(not list((work / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
    print(f"compiler timeout 1500 ms, wall {elapsed} ms")
    if os.name == "nt":
        return
    (work / "started").unlink()
    (work / "release").unlink()
    with subprocess.Popen(command(bit), cwd=app, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            wait_for(work / "started")
            start = time.monotonic()
            p.send_signal(signal.SIGINT)
            out, err = p.communicate(timeout=4)
            elapsed = round((time.monotonic() - start) * 1000)
            require(elapsed <= 2500, ("compiler interrupt", elapsed, out, err))
            failure(out, p.returncode, "cancelled")
        finally:
            (work / "release").touch()
            if p.poll() is None:
                p.kill()
    time.sleep(.2)
    require(not (work / "survived").exists(), "compiler survived interrupt")
    require(not list((work / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
    print(f"compiler interrupt, wall {elapsed} ms")


LIMIT = 1 << 20
NOISE = b'Content-Length: 4\r\n\r\ndone*stopped,reason="breakpoint-hit"\n\xff\x00' + b'x' * LIMIT


def frame(payload, lines=False):
    if lines:
        return payload + b"\r\n"
    return b"Content-Length: %d\r\n\r\n" % len(payload) + payload


def listen(name):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    Path(name + ".tmp").write_text(str(sock.getsockname()[1]))
    Path(name + ".tmp").replace(name)
    return sock


def wait_for(name):
    for _ in range(1200):
        if Path(name).exists():
            return
        time.sleep(.005)
    raise RuntimeError(f"missing {name}")


def worker(role, mode):
    # The unrelated service, backend, program and its worker all share the
    # same executable. Only the two owned process trees may be terminated.
    if role in ("worker", "unrelated"):
        with listen(role):
            wait_for("release")
            Path(role + ".survived").touch()
        return
    if role == "escaped":
        Path("escaped").touch()
        wait_for("release")
        Path("escaped.done").touch()
        return
    if role == "program":
        require(sys.stdin.buffer.read(1) == b"", "expected EOF")
        if mode == "cancel":
            subprocess.Popen([sys.executable, "-B", __file__, "worker", mode])
            wait_for("worker")
        out = sys.stdout.buffer
        out.write(NOISE)
        out.flush()
        sys.stderr.buffer.write(NOISE)
        sys.stderr.buffer.flush()
        Path("drained").touch()
        if mode == "flood":
            while True:
                out.write(NOISE)
        time.sleep(8)
        return

    lines = mode.startswith("line")
    out = sys.stdout.buffer

    def send(data):
        out.write(data)
        out.flush()

    if mode in ("roundtrip", "lines", "cancel", "flood"):
        wait_for("drained")
        sys.stderr.buffer.write(NOISE)
        sys.stderr.buffer.flush()
    if mode == "cancel":
        service = listen("backend")
    if mode == "escaped":
        # Keep the stderr pipe open outside the group, without detaching any
        # long-lived service. Only the child can close its copy.
        subprocess.Popen([sys.executable, "-B", __file__, "escaped", mode],
                         stdout=subprocess.DEVNULL, start_new_session=True)
        wait_for("escaped")
    if mode in ("inherited", "closed-inherited"):
        # The direct backend exits. Its child keeps the output pipe open
        # without answering. Waiting for pipe EOF alone would time out.
        subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(8)"])
        if mode == "closed-inherited":
            send(frame(b"ready") + frame(b"last"))
            Path("sent").touch()
        return
    if mode in ("invalid-utf8", "raw-nul"):
        invalid = b"\xed\xa0\x80" if mode == "invalid-utf8" else b"\x00"
        send(frame(b"ready") + frame(b'{"s":"' + invalid + b'"}'))
    elif mode == "unicode":
        data = frame("调试".encode())
        send(frame(b"ready") + data[:-2])
        time.sleep(.02)
        send(data[-2:])
    elif mode in ("closed-send", "closed-launch", "closed-read"):
        send(frame(b"ready") + frame(b"last"))
        os.close(out.fileno())
        Path("sent").touch()
    elif mode == "trailing":
        send(frame(b"ready"))
        require(sys.stdin.buffer.read(len(frame(b"ack"))) == frame(b"ack"), "bad ack")
        send(b"Content-Length: -1\r\n\r\n")
        Path("sent").touch()
    elif mode in ("limit", "backlog"):
        for _ in range(4):
            send(frame(b"x" * LIMIT))
        if mode == "backlog":
            send(frame(b"!"))
        Path("sent").touch()
    elif mode in ("bad", "large", "huge", "partial", "eof", "line-large"):
        send({"bad": b"Content-Length: -2\r\n\r\n",
              "large": b"Content-Length: 1048577\r\n\r\n",
              "huge": b"Content-Length: 18446744073709551620\r\n\r\n",
              "partial": b"Content-Length: 5\r\n\r\nrea",
              "eof": b"Content-Length: 5\r\n\r\nrea",
              "line-large": b"x" * (LIMIT + 1)}[mode])
        if mode == "eof":
            return
    elif mode == "cleanup-partial":
        require(sys.stdin.buffer.read(1) == b"C", "missing partial frame")
        Path("partial").touch()
    elif mode.startswith("cleanup-"):
        send(frame(b"ready"))
        header = sys.stdin.buffer.readline()
        require(header.startswith(b"Content-Length: ") and sys.stdin.buffer.readline() == b"\r\n", header)
        request = json.loads(sys.stdin.buffer.read(int(header.split(b":")[1])))
        require(request == dict(type="request", seq=13, command="disconnect",
                                arguments=dict(terminateDebuggee=True)), request)
        Path("disconnect").touch()
        if mode != "cleanup-stall":
            send(frame(b"disconnected"))
    elif mode not in ("blocked", "oversend", "silent"):
        ready = frame(b"ready", lines)
        send(ready[:3])
        send(ready[3:])
        if mode in ("roundtrip", "lines", "continue", "flood"):
            request = b"x" * LIMIT if mode in ("roundtrip", "lines") else b"continue"
            raw = request + b"\n" if lines else frame(request)
            require(sys.stdin.buffer.read(len(raw)) == raw, "bad request")
            if mode in ("roundtrip", "lines"):
                send(frame(request, lines) + frame(b"done", lines))
            else:
                Path("continued").touch()
                if mode == "flood":
                    while True:
                        sys.stderr.buffer.write(NOISE)
    time.sleep(8)


def repeat_handles(args, cwd):
    from process_capture import handle_count
    with subprocess.Popen([*args, "repeat", "5000"], cwd=cwd, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as p:
        timer = Timer(40, p.kill)
        timer.start()
        try:
            counts = []
            for pairs in (1, 7):
                for _ in range(pairs):
                    for outcome in ("ok", "protocol_error"):
                        report = json.loads(p.stdout.readline())
                        require(report["result"] == outcome and report["cleanup"] == "confirmed", report)
                counts.append(handle_count(p))
                p.stdin.write(b"1")
                p.stdin.flush()
            require(p.wait(timeout=5) == 0 and counts[0] >= counts[1] > 0, counts)
            print("session handles after 1 and 8 pairs", counts)
        finally:
            timer.cancel()
            if p.poll() is None:
                p.kill()


def check(probe, work):
    args = [probe, Path(sys.executable).resolve(), Path(__file__).resolve()]

    def run(mode, result="ok", budget=5000, confirmed=True):
        cwd = work / mode
        cwd.mkdir()
        start = time.monotonic()
        p = subprocess.run([*args, mode, str(budget)], cwd=cwd, capture_output=True,
                           timeout=budget / 1000 + 4)
        wall = round((time.monotonic() - start) * 1000)
        require(not p.stderr and p.stdout.count(b"\n") == 1, (mode, p.returncode, p.stdout[:200], p.stderr[:200]))
        report = json.loads(p.stdout.decode())
        require(report["result"] == result and report["cleanup"] == ("confirmed" if confirmed else "unconfirmed")
                and p.returncode == int(not confirmed or result != "ok"), (mode, p.returncode, report))
        # Allow 500 ms of host scheduling skew outside the two budgets.
        require(report["cleanup_ms"] <= 2500 and wall <= budget + 2500, (mode, wall, report))
        if result == "timeout":
            require(report["ms"] >= budget - 1, (mode, report))
            print(f"{mode}: budget {budget}, wall {wall}, cleanup {report['cleanup_ms']} ms")
        if mode in ("flood", "continue"):
            require((cwd / "continued").exists(), (mode, report))
        if mode in ("roundtrip", "lines", "cancel", "flood"):
            require(report["program"] >= len(NOISE) * 2 and report["log"] >= len(NOISE), (mode, report))
        return cwd

    for mode in ("roundtrip", "lines", "limit", "closed-read", "closed-inherited", "unicode"):
        run(mode)
    for mode in ("bad", "large", "huge", "line-large", "backlog", "oversend", "eof", "trailing",
                 "closed-send", "closed-launch", "invalid-utf8", "raw-nul", "invalid-send"):
        run(mode, "protocol_error")
    run("inherited", "protocol_error", 2000)
    run("missing", "launch_failed")
    run("expired", "timeout", 50)
    for kind, expected in (("success", "ok"), ("cancel", "cancelled"), ("timeout", "timeout"),
                           ("stall", "timeout"), ("partial", "timeout")):
        cwd = run("cleanup-" + kind, expected, 1000)
        require((cwd / "disconnect").exists() == (kind != "partial"), kind)
        if kind == "partial":
            require((cwd / "partial").exists(), "peer saw no bytes before timeout")
    for mode in ("partial", "silent", "blocked", "continue", "flood"):
        run(mode, "timeout", 2500 if mode == "flood" else 2000 if mode == "continue" else 1000)

    # A delay flag makes survivors observable after Finish, without relying on
    # output from the program or a particular PID reuse/scheduling interval.
    cwd = work / "cancel"
    with subprocess.Popen([*args[1:], "unrelated", "-"], cwd=work) as unrelated:
        try:
            wait_for(work / "unrelated")
            run("cancel", "cancelled")
            (cwd / "release").touch()
            for role in ("backend", "worker"):
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", int((cwd / role).read_text())))
            time.sleep(.2)
            require(not (cwd / "worker.survived").exists() and unrelated.poll() is None, "wrong service ended")
        finally:
            (work / "release").touch()
            unrelated.wait(timeout=5)
        require((work / "unrelated.survived").exists(), "unrelated service did not respond")
    if os.name != "nt":
        try:
            run("escaped", confirmed=False)
        finally:
            (work / "escaped/release").touch()
        wait_for(work / "escaped/escaped.done")
    repeat_handles(args, work)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in {"backend", "program", "worker", "escaped", "unrelated"}:
        worker(*sys.argv[1:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--exe", type=Path, required=True)
        bit = parser.parse_args().exe.resolve()
        with TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            probe = compile_probe(work)
            check(probe, work)
            root = work / "build"
            root.mkdir()
            build_timeout(bit, root, probe)
        print("Sunbit debug session checks passed")
