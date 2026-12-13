"""Exercise one fixed Linux countd process on loopback and retain incremental samples."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import select
import socket
import struct
import subprocess
import sys
import time

from latency import percentiles
from steady import PROJECT, child, line, live_process_usage, send, standalone_environment
from countd_service import request, server

LANES = 4


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def usage(proc, port):
    info = Path("/proc") / str(proc.pid)
    sockets = {os.readlink(fd) for fd in (info / "fd").iterdir()}
    established = sum(fields[3] == "01" and int(fields[1].split(":")[1], 16) == port
                      and f"socket:[{fields[9]}]" in sockets
                      for row in (info / "net/tcp").read_text().splitlines()[1:]
                      if (fields := row.split()))
    return dict(established=established, **live_process_usage(proc))


def admitted(stack, proc, address, last):
    sockets = []
    for n in range(last + 1, last + LANES + 1):
        start = time.perf_counter_ns()
        sock = stack.enter_context(socket.create_connection(address, timeout=12))
        if not select.select([proc.stderr], [], [], 10)[0] or proc.stderr.readline().strip() != f"ACCEPT {n}".encode():
            raise AssertionError(f"missing acceptance {n}")
        sockets.append((sock, start))
    return sockets


def exchange(sock, start, kind):
    data = bytes(range(256))
    sock.sendall(data)
    if kind == "reset":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
        return None
    if kind == "deadline":
        if sock.recv(1) or time.perf_counter_ns() - start < 2_850_000_000:
            raise AssertionError("request deadline or EOF differed")
        return None
    if kind == "slow":
        time.sleep(0.05)
    sock.sendall(b"x")
    sock.shutdown(socket.SHUT_WR)
    with sock.makefile("rb") as stream:
        if stream.read(5) != (len(data) + 1).to_bytes(4, "big"):
            raise AssertionError("incorrect count or missing EOF")
    return time.perf_counter_ns() - start


def wave(pool, proc, address, accepted, faults, sample):
    kinds = ("normal", "slow", "reset", "deadline") if faults else ("normal", "slow", "normal", "normal")
    with ExitStack() as stack:
        clients = admitted(stack, proc, address, accepted)
        busy = usage(proc, address[1]) if sample else None
        if busy and busy["established"] != LANES:
            raise AssertionError(("active connections", busy))
        pending = [pool.submit(exchange, sock, start, k) for (sock, start), k in zip(clients, kinds)]
        timings = [(k, p.result(timeout=15)) for k, p in zip(kinds, pending)]
    return busy, timings


def measure(app, work, seconds, interval, sample_period, emit):
    env = standalone_environment()
    with child([app, "--log-accept"], work, env, "terminate") as proc, ThreadPoolExecutor(LANES) as pool:
        ready = line(proc.stdout)
        if not re.fullmatch(rb"READY [1-9][0-9]*", ready):
            raise AssertionError(ready)
        address = ("127.0.0.1", int(ready.split()[1]))
        baseline = usage(proc, address[1])
        if baseline["established"]:
            raise AssertionError(("expected idle service", baseline))
        emit("ready", pid=proc.pid, port=address[1], idle=baseline)
        busy, _ = wave(pool, proc, address, 0, True, True)
        time.sleep(0.1)
        warm = usage(proc, address[1])
        if warm["established"]:
            raise AssertionError(("expected idle warm service", warm))
        accepted = LANES
        failed = 2
        emit("warm", accepted=accepted, expected_failures=failed, busy=busy, idle=warm)
        start = time.monotonic()
        previous = start
        next_sample = start
        window_start = start
        series = {"normal": [], "slow": []}
        resets = deadlines = 0
        worst_gap = 0
        while time.monotonic() - start < seconds:
            began = time.monotonic()
            gap = began - previous
            worst_gap = max(worst_gap, gap)
            if gap > max(30, 4 * interval):
                raise AssertionError(f"load gap of {gap:.2f}s at {began-start:.2f}s")
            previous = began
            sample = began >= next_sample
            busy, times = wave(pool, proc, address, accepted, sample, sample)
            accepted += LANES
            for kind, duration in times:
                if duration is not None:
                    series[kind].append(duration)
                elif kind == "reset":
                    resets += 1
                else:
                    deadlines += 1
            if sample:
                failed += 2
                time.sleep(0.1)
                idle = usage(proc, address[1])
                if idle["established"]:
                    raise AssertionError(("expected idle between waves", idle))
                end = time.monotonic()
                emit("sample", seconds=round(end-start, 3), window_seconds=round(end-window_start, 3),
                     accepted=accepted, expected_failures=failed, resets=resets, deadlines=deadlines,
                     busy=busy, idle=idle, max_wave_gap_s=round(worst_gap, 4),
                     latency_ms={k: dict(count=len(v), **percentiles(v)) for k, v in series.items()})
                for values in series.values():
                    values.clear()
                window_start = end
                next_sample += sample_period
            time.sleep(max(0, min(began + interval, start + seconds) - time.monotonic()))

        elapsed = time.monotonic() - start
        if time.monotonic() - previous > max(30, 4 * interval):
            raise AssertionError("final load gap")
        # Preserve the last partial latency window rather than discarding it.
        remaining = {k: dict(count=len(v), **percentiles(v)) for k, v in series.items() if v}
        emit("drained", seconds=round(elapsed, 3), accepted=accepted, expected_failures=failed,
             idle=usage(proc, address[1]), latency_ms=remaining)
        with ExitStack() as stack:
            clients = admitted(stack, proc, address, accepted)
            for sock, _ in clients:
                sock.sendall(b"pending")
            send(proc, "terminate")
            out, err = proc.communicate(timeout=15)
            expected = f"STOP {accepted + LANES} {failed + LANES}".encode()
            if proc.returncode != 0 or out.splitlines() != [expected] or err:
                raise AssertionError((proc.returncode, out, err, expected))
            for sock, _ in clients:
                try:
                    if sock.recv(1):
                        raise AssertionError("unexpected reply during stop")
                except ConnectionResetError:
                    pass
        emit("stop", pid=proc.pid, elapsed_seconds=elapsed, stdout=out.decode().strip(), exit_code=proc.returncode)
    with server([app, "1"], work, env) as (fresh, new_address):
        request(new_address, [b"restarted"], 9)
        out, err = fresh.communicate(timeout=15)
        if fresh.returncode or out.splitlines() != [b"STOP 1 0"] or err:
            raise AssertionError((fresh.returncode, out, err))
        emit("restart", pid=fresh.pid, stdout=out.decode().strip(), exit_code=fresh.returncode)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--source-revision", required=True, help="full Git SHA used for the compiler and project")
    ap.add_argument("--output", required=True, type=Path, help="new directory for binary, source manifest and JSONL evidence")
    ap.add_argument("--seconds", type=int, default=48*3600)
    ap.add_argument("--wave-seconds", type=float, default=5)
    ap.add_argument("--sample-seconds", type=float, default=60)
    args = ap.parse_args()
    if sys.platform != "linux":
        ap.error("this measurement reads Linux process-owned TCP socket inodes from procfs")
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_revision):
        ap.error("supply the full source revision")
    if (args.seconds < 1 or not math.isfinite(args.wave_seconds) or args.wave_seconds < 0.1 or
        not math.isfinite(args.sample_seconds) or args.sample_seconds < max(4, args.wave_seconds)):
        ap.error("invalid duration or sampling interval")
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=False)
    bit = args.exe.resolve()
    app = work / "countd"
    env = dict(os.environ, SUNBIT_HOME=str(work/"cache"), GOOSE_HOME=str(work/"cache"))
    project = PROJECT / "bit.project"
    hashes = {p: sha(PROJECT / p) for p in ("main.goose", "bit.project", "bit.lock")}
    with (work / "samples.jsonl").open("x", encoding="utf-8", buffering=1) as log:
        def emit(event, **values):
            stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            log.write(json.dumps(dict(event=event, utc=stamp, **values), separators=(",", ":")) + "\n")
            log.flush()
            os.fsync(log.fileno())
        try:
            subprocess.run([bit, "build", "-O2", "--locked", "--offline", "--project", project, "-o", app],
                           cwd=work, env=env, check=True, timeout=180)
            if any(sha(PROJECT / p) != expected for p, expected in hashes.items()):
                raise AssertionError("the workload source or lock changed during the build")
            emit("build", revision=args.source_revision, bit_sha256=sha(bit), app_sha256=sha(app),
                 sampler_sha256=sha(Path(__file__)), inputs=hashes, platform=platform.platform(),
                 machine=platform.machine(), python=platform.python_version(), optimization="-O2",
                 native_compiler=subprocess.check_output([bit, "toolchain"], cwd=work, env=env,
                                                         text=True, timeout=30).splitlines()[0].strip(),
                 clients=LANES, duration_s=args.seconds, wave_s=args.wave_seconds, sample_s=args.sample_seconds)
            measure(app, work, args.seconds, args.wave_seconds, args.sample_seconds, emit)
        except BaseException as exc:
            emit("error", detail=repr(exc))
            raise


if __name__ == "__main__":
    main()
