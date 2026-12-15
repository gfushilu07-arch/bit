"""Deliver OS events to isolated Sunbit processes. On Windows use a private console."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
import time


def line(stream):
    result = queue.Queue()
    threading.Thread(target=lambda: result.put(stream.readline()), daemon=True).start()
    try:
        return result.get(timeout=15).rstrip(b"\r\n")
    except queue.Empty as err:
        raise AssertionError("timed out waiting for a process marker") from err


@contextmanager
def child(argv, cwd, env, event, *, diagnostics=None):
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" and event == "break" else 0
    with subprocess.Popen(argv, cwd=cwd, env=env, creationflags=flags, bufsize=0, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            yield proc
        except Exception as exc:
            before = proc.poll()
            if diagnostics is not None:
                diagnostics["cleanup"] = dict(pid=proc.pid, before_ns=time.monotonic_ns(),
                                              returncode_before=before, kill_requested=before is None)
            if before is None:
                proc.kill()
            proc.wait(timeout=10)
            if diagnostics is not None:
                diagnostics["cleanup"].update(after_ns=time.monotonic_ns(), returncode_after=proc.returncode)
            if not proc.stderr.closed:
                exc.args = (*exc.args, f"child exit {proc.returncode}, stderr {proc.stderr.read()[-2048:]!r}")
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


def send(proc, event):
    if os.name != "nt":
        proc.send_signal(signal.SIGINT if event == "interrupt" else signal.SIGTERM)
    elif event == "break":
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        # CTRL_C cannot be targeted at a process group. Only this disposable
        # controller and its already launched child share this new console.
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if not kernel.SetConsoleCtrlHandler(None, 1) or not kernel.GenerateConsoleCtrlEvent(0, 0):
            raise ctypes.WinError(ctypes.get_last_error())


def service(argv, cwd, env, active):
    from countd_service import request
    event = ("break" if os.name == "nt" else "terminate") if active else "interrupt"
    if os.name == "posix":
        argv = [sys.executable, "-c", "import os,signal,sys;signal.signal(signal.SIGINT,signal.SIG_DFL);"
                "signal.signal(signal.SIGTERM,signal.SIG_DFL);os.execv(sys.argv[1],sys.argv[1:])", *argv]
    with child([*argv, "--log-accept"], cwd, env, event) as proc:
        ready = line(proc.stdout)
        if not re.fullmatch(rb"READY [1-9][0-9]*", ready):
            raise AssertionError((ready, proc.poll()))
        address = ("127.0.0.1", int(ready.split()[1]))
        peer = None
        try:
            if active:
                request(address, [b"previous"], 8)
                assert line(proc.stderr) == b"ACCEPT 1"
                peer = socket.create_connection(address, timeout=10)
                peer.sendall(b"incomplete")
                assert line(proc.stderr) == b"ACCEPT 2"  # definitely accepted, not just queued
            send(proc, event)
            out, err = proc.communicate(timeout=10)
            if peer:
                try:
                    assert peer.recv(1) == b""
                except ConnectionResetError:
                    pass
            assert (proc.returncode, out.splitlines(), err) == (
                0, [b"STOP 2 1" if active else b"STOP 0 0"], b""), (proc.returncode, out, err)
        finally:
            if peer:
                peer.close()


def lifecycle(argv, cwd, env):
    event = "break" if os.name == "nt" else "terminate"
    if os.name == "posix":
        # exec preserves SIG_IGN. The host owns INT; TERM remains available to the service.
        argv = [sys.executable, "-c", "import os,signal,sys;signal.signal(signal.SIGINT,signal.SIG_IGN);"
                "os.execv(sys.argv[1],sys.argv[1:])", *argv]
    for repeat in (True, False):
        with child(argv, cwd, env, event) as proc:
            assert line(proc.stdout) == (b"ARMED 2" if os.name == "posix" else b"ARMED 3")
            send(proc, event)
            assert line(proc.stdout) == b"FIRST"
            if repeat:
                send(proc, event)
            proc.stdin.write(b"continue\n")
            assert line(proc.stdout) == b"LATCHED"
            if repeat:
                # Windows queues console events asynchronously. Keep the subscription
                # armed until this probe ends. Test restoration in a fresh process
                # with no second event in flight.
                continue
            proc.stdin.write(b"release\n")
            assert line(proc.stdout) == b"RELEASED"
            if os.name == "posix":
                proc.send_signal(signal.SIGINT)  # inherited ignore must survive
            send(proc, event)
            code = proc.wait(timeout=10)
            if os.name == "posix":
                assert code == -signal.SIGTERM, code
            else:
                assert code & 0xffffffff == 0xc000013a, code
            assert not proc.stderr.read()


def dispatch(which, argv, cwd, env):
    argv = list(map(str, argv))
    if os.name == "nt":
        if which == "idle":
            # Finite batch service is already covered in countd_service.py. An
            # unbounded console service must not claim it is stoppable when detached.
            p = subprocess.run(argv, cwd=cwd, env=env, creationflags=subprocess.DETACHED_PROCESS,
                               capture_output=True, timeout=30)
            assert p.returncode == 1 and b"cannot enable stop notifications" in p.stderr and not p.stdout, p
        # Each scenario gets its own controller so ignore state cannot leak.
        result = subprocess.run([sys.executable, Path(__file__).resolve(), which, json.dumps(argv)],
                       cwd=cwd, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE,
                       capture_output=True, timeout=75)
        if result.returncode:
            raise AssertionError((which, result.returncode, result.stdout, result.stderr))
        if which == "concurrent":
            print(result.stdout.decode().strip(), flush=True)
    else:
        perform(which, argv, cwd, env)


def perform(which, argv, cwd, env):
    if which == "concurrent":
        from countd_concurrency import exercise
        exercise(argv, cwd, env)
    elif which == "lifecycle":
        lifecycle(argv, cwd, env)
    else:
        service(argv, cwd, env, which == "active")


if __name__ == "__main__":
    if os.name == "nt":
        # SSH/CI may have started the parent in a new process group with Ctrl+C
        # disabled. Give children of this private console ordinary console defaults.
        import ctypes
        if not ctypes.windll.kernel32.SetConsoleCtrlHandler(None, 0):
            raise ctypes.WinError()
    perform(sys.argv[1], json.loads(sys.argv[2]), Path.cwd(), os.environ)
