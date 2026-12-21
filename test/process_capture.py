"""Exercise argv, separate binary streams, deadlines and direct vs managed cleanup."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

SOURCE = Path(__file__).resolve().parent / "runtime/fixtures/process_capture.goose"
CHILD = """
import json, os, signal, subprocess, sys, time
from pathlib import Path
mode = sys.argv[1]
if mode == "args":
    os.write(1, json.dumps([Path.cwd().name, *sys.argv[2:]]).encode())
    os.write(2, b"\\x00\\xff")
    sys.exit(23)
if mode == "bulk":
    os.write(2, b"E" * 110000)
    os.write(1, b"O" * 110000)
elif mode == "limit":
    os.write(1, b"x" * 4097)
    time.sleep(5)
elif mode == "slow":
    marker = Path(sys.argv[2])
    # The leader may trigger group cleanup the instant marker.exists()
    # succeeds. Publish only after the startup record has been closed.
    pending = marker.with_suffix(".pending")
    pending.write_text("started")
    pending.replace(marker)
    for _ in range(1500):
        if marker.with_suffix(".release").exists():
            marker.write_text("finished")
            break
        time.sleep(0.01)
elif mode in ("inherit", "overflow", "closed"):
    marker = Path(sys.argv[2])
    stream = subprocess.DEVNULL if mode == "closed" else None
    subprocess.Popen([sys.executable, __file__, "slow", str(marker)], cwd=sys.base_prefix,
                     stdout=stream, stderr=stream)
    while not marker.exists():
        time.sleep(0.01)
    if mode == "closed":
        sys.exit(37)
    if mode == "overflow":
        os.write(2, b"diagnostic")
        os.write(1, b"x" * 4097)
        time.sleep(5)
elif mode == "signal":
    os.kill(os.getpid(), signal.SIGTERM)
elif mode == "end-group":
    # Only the managed fixture may signal its own private process group.
    if os.getpgrp() == os.getpgid(os.getppid()):
        sys.exit(99)
    os.killpg(os.getpgrp(), signal.SIGKILL)
elif mode == "zero":
    assert not sys.stdin.buffer.read(1)
"""


def handle_count(proc):
    if os.name == "nt":
        count = ctypes.c_ulong()
        if not ctypes.windll.kernel32.GetProcessHandleCount(ctypes.c_void_p(proc._handle), ctypes.byref(count)):
            raise ctypes.WinError()
        return count.value
    if sys.platform == "darwin":
        # PROC_PIDLISTFDS returns one {int32 fd, uint32 type} per descriptor.
        buf = ctypes.create_string_buffer(65536)
        size = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(proc.pid, 1, 0, buf, len(buf))
        assert 0 < size < len(buf) and size % 8 == 0, size
        return size // 8
    return len(list(Path(f"/proc/{proc.pid}/fd").iterdir()))


def measure_handles(cmd, bit, work, env):
    with subprocess.Popen([*cmd, "--repeat", bit, "probe"], cwd=work, env=env) as proc:
        try:
            counts = []
            for i in (0, 7):
                ready = work / f"ready{i}"
                end = time.monotonic() + 30
                while not ready.exists() and proc.poll() is None and time.monotonic() < end:
                    time.sleep(0.01)
                assert ready.exists(), proc.poll()
                counts.append(handle_count(proc))
                (work / f"next{i}").touch()
            assert proc.wait(timeout=5) == 0
            print("managed handles after 1 and 8 success/error pairs:", counts)
            assert counts[1] <= counts[0], counts
        finally:
            if proc.poll() is None:
                proc.kill()
    for name in ("ready0", "ready7", "next0", "next7"):
        (work / name).unlink()


def exercise(cmd, work, cwd, child, env, managed):
    def capture(exe, args, *, directory=cwd, timeout=4000, limit=131072, expected, out=b"", err=b"", code=0):
        run = subprocess.run([*cmd, work, exe, directory, str(timeout), str(limit), *args], cwd=work,
                             env=env, capture_output=True, timeout=12)
        if run.returncode or run.stderr:
            raise AssertionError((cmd, args, run.returncode, run.stdout, run.stderr))
        status, detail, elapsed = run.stdout.decode().strip().split()
        if status != expected or (int(detail) >= 0 if code is None else int(detail) != code):
            raise AssertionError((args, status, detail, expected, code))
        if (work / "stdout.bin").read_bytes() != out or (work / "stderr.bin").read_bytes() != err:
            raise AssertionError(f"{cmd} produced different stream bytes for {args}")

        return int(elapsed) / 1_000_000

    interpreter = Path(sys.executable).resolve()
    args = ["", "空 格", 'quote"slash\\', "x & y", "末尾\\"]
    capture(interpreter, [child, "args", *args], expected="exited", code=23,
            out=json.dumps([cwd.name, *args]).encode(), err=b"\x00\xff")
    capture(interpreter, [child, "bulk"], expected="exited", limit=110000, out=b"O"*110000, err=b"E"*110000)
    capture(interpreter, [child, "limit"], expected="limit", limit=4096, out=b"x"*4096)
    capture(interpreter, [child, "zero"], expected="exited", limit=0)
    capture(work / "absent", [], expected="start", code=None)
    capture(interpreter, [], directory=work / "missing", expected="start", code=None)
    capture("relative", [], expected="invalid")
    capture(interpreter, [], timeout=0, expected="invalid")
    if os.name != "nt":
        capture(interpreter, [child, "signal"], expected="signaled", code=signal.SIGTERM)
        if managed:
            capture(interpreter, [child, "end-group"], expected="signaled", code=signal.SIGKILL)
        # Give the native fixture a host's signal state. Only the launched
        # child should get default dispositions and an empty mask.
        if len(cmd) == 1:
            old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGTERM])
            try:
                capture(interpreter, [child, "signal"], expected="signaled", code=signal.SIGTERM)
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
            old_handler = signal.signal(signal.SIGTERM, signal.SIG_IGN)
            try:
                capture(interpreter, [child, "signal"], expected="signaled", code=signal.SIGTERM)
            finally:
                signal.signal(signal.SIGTERM, old_handler)
    # Hold the descendant until explicitly released *after* capture has
    # returned. No dependence on how much of a fixed sleep is left.
    marker = work / "marker"
    capture(interpreter, [child, "slow", marker], expected="timeout", timeout=2000)
    finished = work / "descendant.done"
    elapsed = capture(interpreter, [child, "inherit", finished], expected="timeout", timeout=2000)
    markers = [marker, finished]
    if managed:
        if os.name == "posix" and len(cmd) == 1:
            # A host that auto-reaps children cannot keep a group leader
            # waitable. Prove that setup fails before creating a child.
            refused = work / "not-started"
            old = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
            try:
                capture(interpreter, [child, "slow", refused], expected="start", code=None)
            finally:
                signal.signal(signal.SIGCHLD, old)
            assert not refused.exists()
        overflow = work / "overflow.done"
        capture(interpreter, [child, "overflow", overflow], expected="limit", limit=4096,
                out=b"x"*4096, err=b"diagnostic")
        # Normal exit with no inherited pipes must also clean up the group,
        # while preserving the leader's actual exit code.
        closed = work / "closed.done"
        capture(interpreter, [child, "closed", closed], expected="exited", code=37)
        markers.extend([overflow, closed])
        print(f"managed 2000ms deadline, returned in {elapsed:.1f}ms including cleanup")
    for path in markers:
        assert path.read_text() == "started", path
        path.with_suffix(".release").touch()
    if managed:
        time.sleep(0.5)
    else:
        deadline = time.monotonic() + 5
        while finished.read_text() != "finished" and time.monotonic() < deadline:
            time.sleep(0.05)
    for path in markers:
        want = "finished" if path == finished and not managed else "started"
        assert path.read_text() == want, (path, managed, want)
        path.with_suffix(".release").unlink()
        path.unlink()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", required=True, type=Path)
    bit = ap.parse_args().exe.resolve()
    with TemporaryDirectory(prefix="sunbit capture ") as tmp:
        work = Path(tmp)
        cwd = work / "工作 dir"
        cwd.mkdir()
        child = work / "child program.py"
        child.write_text(CHILD, encoding="utf-8")
        env = dict(os.environ, SUNBIT_HOME=str(work / "cache"))
        env.pop("SUNBIT_FIXTURE_MANAGED", None)
        native = work / ("capture.exe" if os.name == "nt" else "capture")
        for level in ("-O0", "-O2"):
            subprocess.run([bit, "build", level, SOURCE, "-o", native], cwd=work, env=env, check=True)
            for cmd in ([native], [bit, "run", level, SOURCE, "--"]):
                for managed in (False, True):
                    settings = dict(env, SUNBIT_FIXTURE_MANAGED="1") if managed else env
                    exercise(cmd, work, cwd, child, settings, managed)
                    if managed and cmd[0] == native:
                        measure_handles(cmd, bit, work, settings)
                    else:
                        subprocess.run([*cmd, "--repeat", bit], cwd=work, env=settings, check=True, timeout=30)
            print(f"{level} process argv, binary capture, limits, deadline and cleanup passed on JIT and native")


if __name__ == "__main__":
    main()
