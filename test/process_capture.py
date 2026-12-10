"""Exercise argv, separate binary streams, deadlines and direct-child cleanup."""
import argparse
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
    Path(sys.argv[2]).write_text("started")
    time.sleep(2)
    Path(sys.argv[2]).write_text("survived")
elif mode == "inherit":
    task = "import pathlib,sys,time;time.sleep(2);pathlib.Path(sys.argv[1]).write_text('finished')"
    subprocess.Popen([sys.executable, "-c", task, sys.argv[2]], cwd=sys.base_prefix)
elif mode == "signal":
    os.kill(os.getpid(), signal.SIGTERM)
elif mode == "zero":
    assert not sys.stdin.buffer.read(1)
"""


def exercise(cmd, work, cwd, child, env):
    def capture(exe, args, *, directory=cwd, timeout=4000, limit=131072, expected, out=b"", err=b"", code=0):
        run = subprocess.run([*cmd, work, exe, directory, str(timeout), str(limit), *args], cwd=work,
                             env=env, capture_output=True, timeout=12)
        if run.returncode or run.stderr:
            raise AssertionError((cmd, args, run.returncode, run.stdout, run.stderr))
        status, detail = run.stdout.decode().strip().split()
        if status != expected or (int(detail) >= 0 if code is None else int(detail) != code):
            raise AssertionError((args, status, detail, expected, code))
        if (work / "stdout.bin").read_bytes() != out or (work / "stderr.bin").read_bytes() != err:
            raise AssertionError(f"{cmd} produced different stream bytes for {args}")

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
    marker = work / "marker"
    capture(interpreter, [child, "slow", marker], expected="timeout", timeout=900)
    finished = work / "descendant.done"
    capture(interpreter, [child, "inherit", finished], expected="timeout", timeout=900)
    if finished.exists():
        raise AssertionError("capture waited for the descendant after the deadline")
    deadline = time.monotonic() + 5
    while not finished.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if finished.read_text() != "finished":
        raise AssertionError("descendant did not finish independently")
    finished.unlink()
    if marker.read_text() != "started":
        raise AssertionError("direct child survived the deadline")
    marker.unlink()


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
        native = work / ("capture.exe" if os.name == "nt" else "capture")
        for level in ("-O0", "-O2"):
            subprocess.run([bit, "build", level, SOURCE, "-o", native], cwd=work, env=env, check=True)
            for cmd in ([native], [bit, "run", level, SOURCE, "--"]):
                exercise(cmd, work, cwd, child, env)
                subprocess.run([*cmd, "--repeat", bit], cwd=work, env=env, check=True, timeout=30)
            print(f"{level} process argv, binary capture, limits, deadline and cleanup passed on JIT and native")


if __name__ == "__main__":
    main()
