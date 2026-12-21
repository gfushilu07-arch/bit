"""Check bit dev restart, port handover and process-tree teardown on each platform."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import queue
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from project_dev import replace

# Use ordinary process::run to keep descendants in the supervisor's group.
# The version is compiled into the source, never read from the edited file.
SOURCE = """import os;
import process;
fn main() {
    assert(write_file("entered-VERSION", "ready"));
    var python: u8[>..] = [];
    assert(env("SUNBIT_TEST_PYTHON", python));
    var out: u8[1024] = [0; 1024];
    var err: u8[1024] = [0; 1024];
    let result = process::run(python, ["-I", "server.py", "VERSION"], "", 60000, out, err);
    write_stderr(err[..result.stderr_len]);
    exit(1);
}
"""

# The first generation reserves an OS-assigned loopback port. Later generations
# must bind the same port. Clients half-close first to keep TIME_WAIT off it.
SERVER = """import os, socket, sys, threading, time
from pathlib import Path
version = sys.argv[1]
port = Path("port")
def guard():
    for _ in range(2000):
        if Path("release-" + version).exists():
            Path("survived-" + version).touch()
            break
        time.sleep(.02)
    os._exit(2)
threading.Thread(target=guard, daemon=True).start()
with socket.socket() as server:
    option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
    server.setsockopt(socket.SOL_SOCKET, option, 1)
    server.bind(("127.0.0.1", int(port.read_text()) if port.exists() else 0))
    server.listen()
    if not port.exists():
        port.write_text(str(server.getsockname()[1]))
    with open("starts", "a") as log:
        print(version, file=log)
    while True:
        peer, _ = server.accept()
        with peer:
            assert peer.recv(1) == b""
            peer.sendall(version.encode())
"""


def source(version):
    return SOURCE.replace("VERSION", version).encode()


def stop(proc):
    start = time.monotonic_ns()
    proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
    code = proc.wait(timeout=5)
    assert code == 0, code
    return time.monotonic_ns() - start


@contextmanager
def launch(command, cwd, env, *, blocked=False):
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with subprocess.Popen(command, env=env, cwd=cwd, creationflags=flags,
                          stdout=subprocess.PIPE if blocked else subprocess.DEVNULL,
                          stderr=subprocess.PIPE, stdin=subprocess.DEVNULL) as proc:
        try:
            yield proc
        finally:
            if proc.poll() is None:
                try:
                    stop(proc)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)


def wait_until(proc, predicate, what):
    end = time.monotonic() + 15
    while not predicate():
        if proc.poll() is not None or time.monotonic() > end:
            raise AssertionError((what, proc.returncode))
        time.sleep(.005)


def response(address):
    with socket.create_connection(address, timeout=2) as peer:
        peer.shutdown(socket.SHUT_WR)
        with peer.makefile("rb") as reply:
            return reply.read(128).decode()


def released(root, address, *versions):
    # A survivor can publish its marker only after the supervisor has
    # reported a replacement, a failed check or a successful interrupt.
    for name in versions:
        (root / ("release-" + name)).touch()
    time.sleep(.2)
    assert not list(root.glob("survived-*")), versions
    with socket.socket() as probe:
        probe.bind(address)


def service(command, root, env, *, tests=False):
    entry = root / ("tests/listen_test.goose" if tests else "main.goose")
    first = "test" if tests else "initial"
    replace(entry, source(first))
    messages = queue.Queue()
    history = []

    def read_events():
        for line in proc.stderr:
            messages.put((time.monotonic_ns(), line.rstrip()))
        messages.put((time.monotonic_ns(), None))

    def event(expected):
        limit = time.monotonic() + 15
        while True:
            try:
                stamp, line = messages.get(timeout=max(0, limit - time.monotonic()))
            except queue.Empty:
                raise AssertionError((expected, history[-12:])) from None
            history.append(line)
            if line is None or line.startswith(b"bit dev: "):
                assert line == b"bit dev: " + expected, (expected, history[-12:])
                return stamp

    def started(name):
        path = root / "starts"
        wait_until(proc, lambda: path.exists() and name in path.read_text().splitlines(), name)

    def save(version):
        replace(entry, source(version))
        return time.monotonic_ns()

    def handover(version):
        entered = root / ("entered-" + version)
        assert not entered.exists()
        saved = save(version)
        checking = event(b"checking")
        running = event(b"testing" if tests else b"running")
        # Includes child startup, compilation and the first write. Poll for
        # all five bytes, not merely creation of a still-empty file.
        wait_until(proc, lambda: entered.exists() and entered.stat().st_size == 5, entered)
        compiled = time.monotonic_ns()
        started(version)
        assert response(address) == version
        received = time.monotonic_ns()
        assert saved < checking < running < compiled < received
        return dict(detect_ns=checking - saved, check_ns=running - checking,
                    compile_startup_ns=compiled - running, takeover_ns=received - running)

    with launch(command, root.parent, env) as proc:
        thread = threading.Thread(target=read_events, daemon=True)
        thread.start()
        event(b"checking")
        event(b"testing" if tests else b"running")
        started(first)
        address = ("127.0.0.1", int((root / "port").read_text()))
        assert response(address) == first
        timings = {}
        latest = "test-edited" if tests else "edited"
        timings["edit"] = handover(latest)
        (root / ("release-" + first)).touch()
        if not tests:
            # Multiple rapid saves and another edit during restart. Both
            # generations might start, but the final response must be current.
            for i in range(8):
                save(f"burst{i}")
            event(b"checking")
            save("latest")
            started("latest")
            for _ in range(3):
                assert response(address) == "latest"
            time.sleep(.25)
            assert (root / "starts").read_text().splitlines().count("latest") == 1
            while not messages.empty():
                _, line = messages.get_nowait()
                assert line in (b"bit dev: checking", b"bit dev: running"), line
            replace(entry, b"fn main() { missing_after_restart(); }\n")
            event(b"checking")
            event(b"failed")
            assert any(b"missing_after_restart" in line for line in history)
            released(root, address, *(root / "starts").read_text().splitlines())
            latest = "repaired"
            timings["repair"] = handover(latest)
        # The listener is waiting in accept. Interrupting only its parent
        # would leave it alive and still holding the port.
        timings["interrupt_ns"] = stop(proc)
        thread.join(timeout=5)
        assert not thread.is_alive()
    released(root, address, latest)
    return timings


def blocked_output(command, root, env):
    # Two simultaneous producers. Leave both pipes unread, including during
    # shutdown, so a supervisor trying to print its stats can deadlock too.
    replace(root / "main.goose", b"""import os;
thread_fn flood() {
    assert(write_file("stdout", "started"));
    while true { write_stdout("xxxxxxxxxxxxxxxxxxxxxxxx"); }
}
fn main() {
    let id = thread_spawn(flood);
    assert(write_file("stderr", "started"));
    while true { write_stderr("yyyyyyyyyyyyyyyyyyyyyyyy"); }
}
""")
    with launch(command, root.parent, env, blocked=True) as proc:
        for stream in ("stdout", "stderr"):
            wait_until(proc, (root / stream).exists, stream)
        time.sleep(.3)
        return stop(proc)


def blocked_diagnostic(command, root, env):
    # Leave the long diagnostic unread. The check must still finish and
    # remain interruptible when no child process is writing to the pipes.
    replace(root / "main.goose", b"fn main() { unknown_" + b"a" * 250000 + b"(); }\n")
    with launch([*command, "--check"], root.parent, env, blocked=True) as proc:
        events = queue.Queue()

        def read_status():
            for line in proc.stdout:
                events.put(line.rstrip())

        reader = threading.Thread(target=read_status, daemon=True)
        reader.start()
        assert events.get(timeout=10) == b"bit dev: checking"
        assert events.get(timeout=10) == b"bit dev: failed"
        elapsed = stop(proc)
        reader.join(timeout=5)
        assert not reader.is_alive()
        assert b"unknown_" in proc.stderr.read()
        return elapsed


def check(bit, work):
    env = dict(os.environ, SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="",
               SUNBIT_TEST_PYTHON=sys.executable)
    env.pop("SUNBIT_CACHE_DIR", None)
    result = {"platform": platform.platform(), "python": platform.python_version(),
              "version": subprocess.check_output([bit, "version"], timeout=10).decode().strip()}
    for tests in (False, True):
        root = work / ("应用 demo" if not tests else "测试 demo")
        subprocess.run([bit, "init", root], cwd=work, env=env, check=True, timeout=15)
        (root / "server.py").write_text(SERVER, encoding="utf-8")
        if tests:
            (root / "tests").mkdir()
        lock = root / "bit.lock"
        original = lock.read_bytes()
        command = [bit, "dev", "--project", root / "bit.project", "--locked", "--offline"]
        if tests:
            command.append("--test")
        result["test" if tests else "run"] = service(command, root, env, tests=tests)
        if not tests:
            result["blocked_interrupt_ns"] = blocked_output(command, root, env)
            result["diagnostic_interrupt_ns"] = blocked_diagnostic(command, root, env)
        assert lock.read_bytes() == original
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not args.console:
        child = subprocess.run([sys.executable, "-I", "-B", __file__, *sys.argv[1:], "--console"],
                               creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True, timeout=180)
        sys.stdout.buffer.write(child.stdout)
        sys.stderr.buffer.write(child.stderr)
        raise SystemExit(child.returncode)
    with TemporaryDirectory(prefix="Sunbit process ") as tmp:
        result = check(args.exe.resolve(), Path(tmp).resolve())
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    print("Sunbit dev process tree, restart and interrupt checks passed", result)
