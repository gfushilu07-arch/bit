"""Measure a single foreground command on macOS or Linux, including spawn."""
import os
import re
import selectors
import signal
import socket
import subprocess
import sys
from contextlib import ExitStack
from time import monotonic_ns, sleep

OUTPUT_LIMIT = 1 << 20
READY = re.compile(rb"READY ([1-9][0-9]{0,4})\r?\n")


def run(argv, cwd, env, *, service=False, timeout=120):
    """Return unstripped output and observed timings, including ordinary failures.

    For countd, first_ns ends at READY, before the request. The caller checks
    any prefix and STOP. Peak is wait4's high-water mark, not a sum over a
    process tree. On Linux this can include memory inherited before exec.
    """
    stdout, stderr, reply = bytearray(), bytearray(), bytearray()
    first_ns = None
    line_start = 0
    client = None

    def remaining():
        seconds = (deadline - monotonic_ns()) / 1e9
        if seconds <= 0:
            raise subprocess.TimeoutExpired(argv, timeout, output=bytes(stdout), stderr=bytes(stderr))
        return seconds

    with ExitStack() as stack:
        selector = stack.enter_context(selectors.DefaultSelector())
        start = monotonic_ns()
        deadline = start + int(timeout * 1e9)
        proc = stack.enter_context(subprocess.Popen(
            argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True, bufsize=0))
        try:
            selector.register(proc.stdout, selectors.EVENT_READ, stdout)
            selector.register(proc.stderr, selectors.EVENT_READ, stderr)
            while selector.get_map():
                for key, _ in selector.select(remaining()):
                    if key.fileobj is client:
                        try:
                            chunk = client.recv(5 - len(reply))
                        except BlockingIOError:
                            continue
                        reply.extend(chunk)
                        if not chunk or len(reply) > 4:
                            if reply != (16).to_bytes(4, "big"):
                                raise RuntimeError(f"bad countd reply: {bytes(reply)!r}")
                            selector.unregister(client)
                        continue

                    data = os.read(key.fd, 65536)
                    received = monotonic_ns()
                    if not data:
                        selector.unregister(key.fileobj)
                        continue
                    if len(stdout) + len(stderr) + len(data) > OUTPUT_LIMIT:
                        raise RuntimeError(f"output exceeded {OUTPUT_LIMIT} bytes: {argv!r}")
                    key.data.extend(data)
                    if key.data is not stdout or first_ns is not None or b"\n" not in data:
                        continue
                    if not service:
                        first_ns = received - start
                        continue

                    while (end := stdout.find(b"\n", line_start)) >= 0:
                        line = stdout[line_start:end + 1]
                        line_start = end + 1
                        match = READY.fullmatch(line)
                        if not match:
                            if line.startswith(b"READY"):
                                raise RuntimeError(f"invalid countd readiness: {line[:100]!r}")
                            continue
                        first_ns = received - start
                        port = int(match[1])
                        if port > 65535:
                            raise RuntimeError(f"invalid countd port: {port}")
                        # The response may arrive while the child is writing
                        # diagnostics. Drain all three streams through EOF.
                        client = stack.enter_context(socket.socket())
                        client.settimeout(remaining())
                        client.connect(("127.0.0.1", port))
                        client.settimeout(remaining())
                        client.sendall(bytes(range(16)))
                        client.shutdown(socket.SHUT_WR)
                        client.setblocking(False)
                        selector.register(client, selectors.EVENT_READ)
                        break

            # A child may close both pipes and keep running. Popen.wait()
            # would consume the status before we could collect its RSS.
            # Pipe EOF normally precedes exit by a few microseconds. Avoid
            # adding a scheduler tick to the timings of short-lived programs.
            spin_until = monotonic_ns() + 100_000
            while True:
                remaining()
                pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
                if pid:
                    wall_ns = monotonic_ns() - start
                    proc.returncode = os.waitstatus_to_exitcode(status)
                    break
                if monotonic_ns() >= spin_until:
                    sleep(min(remaining(), 0.001))
        finally:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    # On macOS an exiting group leader can still be waitable
                    # when killpg reports EPERM. Preserve the original error
                    # only if we can actually reap it.
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        raise
                proc.wait()

    if service and first_ns is None and proc.returncode == 0:
        raise RuntimeError(f"missing countd readiness: {stdout[:200]!r}, {stderr[:200]!r}")
    return dict(code=proc.returncode, wall_ns=wall_ns, first_ns=first_ns,
                peak_bytes=usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
                stdout=stdout.decode("utf-8", "replace"), stderr=stderr.decode("utf-8", "replace"))
