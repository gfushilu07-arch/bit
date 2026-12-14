"""Run an offline Sunbit TCP service against an independent loopback client."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

PROJECT = Path(__file__).resolve().parents[1] / "examples/countd"


@contextmanager
def server(command, cwd, env):
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            lines = queue.Queue()
            reader = threading.Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True)
            reader.start()
            try:
                first = lines.get(timeout=45)
            except queue.Empty as error:
                raise RuntimeError(f"no readiness line from {command}") from error
            match = re.fullmatch(rb"READY ([1-9][0-9]*)\r?\n", first)
            if not match:
                proc.kill()
                raise RuntimeError(f"unexpected startup: {first!r}, {proc.communicate(timeout=5)}")
            yield proc, ("127.0.0.1", int(match[1]))
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
            reader.join(timeout=5)


def request(address, chunks, expected):
    with socket.create_connection(address, timeout=15) as sock:
        for chunk in chunks:
            sock.sendall(chunk)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as incoming:
            # The fifth byte must be EOF, including on an over-limit request.
            reply = incoming.read(5)
        if reply != expected.to_bytes(4, "big"):
            raise AssertionError(f"wanted {expected}, got {reply!r}")


def exercise(command, cwd, env):
    with server(command, cwd, env) as (proc, address):
        request(address, [], 0)
        request(address, [bytes(range(256))] * 256, 65536)
        request(address, [b"a" * 65536, b"b"], 0xffffffff)
        request(address, [b"next" * 65], 260)
        request(address, [b"oversized" * 1024] * 32, 0xffffffff)
        started = time.monotonic()
        with socket.create_connection(address, timeout=15) as idle:
            idle.sendall(b"unfinished")
            # Start before connect: a slow accept can only extend this interval.
            # Only small clock/scheduler tolerance is needed at the lower bound.
            if idle.recv(1):
                raise AssertionError("unfinished request unexpectedly received data")
            elapsed = time.monotonic() - started
            if elapsed < 2.85:
                raise AssertionError(f"three-second request deadline expired after {elapsed:.3f}s")
        request(address, [b"after", b" timeout"], 13)
        out, err = proc.communicate(timeout=15)
        if (proc.returncode, out.splitlines(), err) != (0, [b"STOP 7 3"], b""):
            raise AssertionError((command, proc.returncode, out, err))


def check_physical_closes(bit, project, root, env, include):
    """Measure one listener plus each accepted connection, excluding the OS backlog."""
    from countd_stop import dispatch
    sys.path.insert(0, str(PROJECT.parents[1] / "scripts"))
    import toolchain as tc

    cc = tc.test_cc(os.environ.get("GOOSE_CC"))
    program = root / "counted.c"
    probe = root / ("counted" + tc.EXE_SUFFIX)
    driver = Path(__file__).resolve().parent / "runtime/fixtures/tcp_close_counts.c"
    subprocess.run([bit, "-O2", "--standalone", "--offline", "-o", program, project / "main.goose"], cwd=root,
                   env=env, check=True, timeout=120)
    inc = "/I" if cc.style == "msvc" else "-I"
    ok, log = cc.compile([program, driver], probe, opt=2, extra=[inc + str(include.resolve())],
                         libs=tc.async_driver_link(bit, cc))
    if not ok:
        raise RuntimeError(log)
    dispatch("concurrent", [probe], root, standalone_environment())
    counts = (root / "tcp-counts.txt").read_text(encoding="ascii").splitlines()
    if counts != ["6 6 6", "45 45 45"]:
        raise AssertionError(f"TCP opens, closes and callbacks: {counts}")
    print(f"countd TCP opens, closes and callbacks: {counts}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--project", type=Path, default=PROJECT, help="project to copy and exercise offline")
    parser.add_argument("--target", choices=RELEASE_TARGETS, help="verify the architecture of each native output")
    parser.add_argument("--check-concurrency", action="store_true", help="require bounded concurrent acceptance")
    parser.add_argument("--check-stop", action="store_true", help="require graceful OS stop, cleanup and handler release")
    parser.add_argument("--uv-include", type=Path, help="also count physical TCP closes with the matching libuv headers")
    parser.add_argument("--observe-stop", action="store_true", help="report native POSIX SIGTERM behavior")
    args = parser.parse_args()
    bit = args.exe.resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit count service ") as tmp:
        root = Path(tmp)
        project = root / "source"
        shutil.copytree(args.project, project, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        original = (project / "bit.lock").read_bytes()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
        if "GOOSE_CC" in os.environ:
            env["GOOSE_CC"] = os.environ["GOOSE_CC"]
        env.update(SUNBIT_HOME=str(root / "cache"), GOOSE_HOME=str(root / "cache"))
        flags = ["--project", project / "bit.project", "--locked", "--offline"]
        subprocess.run([bit, "check", *flags], cwd=root, env=env, check=True, timeout=120)
        for opt in ("-O0", "-O2"):
            binary = root / ("countd" + opt + bit.suffix)
            subprocess.run([bit, "build", *flags, opt, "-o", binary], cwd=root, env=env, check=True, timeout=120)
            if args.target:
                check_release_target(binary, args.target)
            native_env = standalone_environment()
            invalid = subprocess.run([binary, "0"], env=native_env, cwd=root, capture_output=True, timeout=10)
            usage = [[b"usage: countd [--log-accept] [positive-request-count]"]]
            if not args.check_stop:
                usage.append([b"usage: countd [positive-request-count]"])  # original project
            if invalid.returncode != 2 or invalid.stdout or invalid.stderr.splitlines() not in usage:
                raise AssertionError(invalid)
            exercise([binary, "7"], root, native_env)
            exercise([bit, "run", *flags, opt, "--", "7"], root, env)
            print(f"{opt} native and JIT: counts, request limit, timeout, recovery and clean stop passed", flush=True)
            if args.check_concurrency:
                from countd_stop import dispatch
                dispatch("concurrent", [binary], root, native_env)
                dispatch("concurrent", [bit, "run", *flags, opt, "--"], root, env)
            if args.check_stop:
                from countd_stop import dispatch
                jit = [bit, "run", *flags, opt, "--"]
                for case in ("idle", "active"):
                    dispatch(case, [binary], root, native_env)
                    dispatch(case, jit, root, env)
                print(f"{opt} native and JIT: idle STOP 0 0 and in-flight STOP 2 1 verified", flush=True)
        if args.check_stop:
            fixture = Path(__file__).resolve().parent / "runtime/fixtures/stop_lifecycle.goose"
            probe = root / ("lifecycle" + bit.suffix)
            subprocess.run([bit, "build", "--offline", "-O2", "-o", probe, fixture], cwd=root,
                           env=env, check=True, timeout=120)
            dispatch("lifecycle", [probe], root, native_env)
            dispatch("lifecycle", [bit, "run", "--offline", "-O2", fixture], root, env)
            print("Native and JIT: repeated signals, cancellation and restored process dispositions verified")
        if args.uv_include:
            check_physical_closes(bit, project, root, env, args.uv_include)
        if args.observe_stop and os.name == "posix":
            with server([binary], root, native_env) as (proc, _):
                proc.send_signal(signal.SIGTERM)
                out, err = proc.communicate(timeout=10)
                print(f"Native SIGTERM while accepting: exit {proc.returncode}, stdout {out!r}, stderr {err!r}")
        if original != (project / "bit.lock").read_bytes():
            raise AssertionError("offline check, run or build changed the original lock")


if __name__ == "__main__":
    main()
