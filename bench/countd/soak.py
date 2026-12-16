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
import shutil
import socket
import struct
import subprocess
import sys
import time

from latency import percentiles
from soak_report import check_build, run_directory, timestamp, unique_fields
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


def note_failure(trace, proc, exc, stage):
    # Record the event here, before waiting for other futures or stopping the
    # process. Each worker owns its trace until the executor has joined it.
    trace["failed_ns"] = time.monotonic_ns()
    trace["failed_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    trace["returncode_at_failure"] = proc.poll()
    trace["error"] = repr(exc)
    trace["failed_stage"] = stage
    if "accept_seen_ns" in trace:
        trace["after_accept_ms"] = {key[:-3]: (ns - trace["accept_seen_ns"]) / 1e6
                                    for key, ns in trace.items()
                                    if key.endswith("_ns") and ns >= trace["accept_seen_ns"]}


def admitted(stack, proc, address, traces):
    sockets = []
    for trace in traces:
        n = trace["connection"]
        trace["connect_ns"] = time.monotonic_ns()
        try:
            sock = stack.enter_context(socket.create_connection(address, timeout=12))
            trace["connected_ns"] = time.monotonic_ns()
            if not select.select([proc.stderr], [], [], 10)[0] or proc.stderr.readline().strip() != f"ACCEPT {n}".encode():
                raise AssertionError(f"missing acceptance {n}")
            trace["accept_seen_ns"] = time.monotonic_ns()
        except Exception as exc:
            note_failure(trace, proc, exc, "accept" if "connected_ns" in trace else "connect")
            raise
        sockets.append(sock)
    return sockets


def exchange(sock, trace, proc):
    kind = trace["kind"]
    trace["worker_ns"] = time.monotonic_ns()
    stage = "first_write"
    try:
        data = bytes(range(256))
        trace["first_write_ns"] = time.monotonic_ns()
        sock.sendall(data)
        trace["first_sent_ns"] = time.monotonic_ns()
        if kind == "reset":
            stage = "reset"
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            sock.close()
            return None
        if kind == "deadline":
            stage = "deadline"
            if sock.recv(1) or time.monotonic_ns() - trace["connect_ns"] < 2_850_000_000:
                raise AssertionError("request deadline or EOF differed")
            return None
        if kind == "slow":
            time.sleep(0.05)
        stage = "second_write"
        trace["second_write_ns"] = time.monotonic_ns()
        sock.sendall(b"x")
        trace["second_sent_ns"] = time.monotonic_ns()
        stage = "shutdown"
        sock.shutdown(socket.SHUT_WR)
        trace["half_closed_ns"] = time.monotonic_ns()
        stage = "reply"
        with sock.makefile("rb") as stream:
            reply = stream.read(5)
            trace["reply_bytes"] = len(reply)
            if reply != (len(data) + 1).to_bytes(4, "big"):
                raise AssertionError("incorrect count or missing EOF")
        return time.monotonic_ns() - trace["connect_ns"]
    except Exception as exc:
        note_failure(trace, proc, exc, stage)
        raise


def record_peaks(peaks, traces):
    for t in traces:
        if t["kind"] not in ("normal", "slow"):
            continue
        by_kind = peaks.setdefault(t["kind"], {})
        for name, first, last in (("accept_wait", "connect_ns", "accept_seen_ns"),
                                  ("before_write", "accept_seen_ns", "first_write_ns"),
                                  ("between_writes", "first_sent_ns", "second_write_ns")):
            elapsed = (t[last] - t[first]) / 1e6
            if name not in by_kind or elapsed > by_kind[name]["ms"]:
                by_kind[name] = dict(ms=elapsed, connection=t["connection"])


def wave(pool, proc, address, accepted, faults, sample, diagnostics, peaks):
    kinds = ("normal", "slow", "reset", "deadline") if faults else ("normal", "slow", "normal", "normal")
    traces = [dict(connection=accepted + i, kind=k) for i, k in enumerate(kinds, 1)]
    with ExitStack() as stack:
        try:
            clients = admitted(stack, proc, address, traces)
            busy = usage(proc, address[1]) if sample else None
            if busy and busy["established"] != LANES:
                raise AssertionError(("active connections", busy))
            pending = []
            for sock, trace in zip(clients, traces):
                trace["submitted_ns"] = time.monotonic_ns()
                pending.append(pool.submit(exchange, sock, trace, proc))
            timings = [(k, p.result(timeout=15)) for k, p in zip(kinds, pending)]
        except Exception:
            diagnostics.update(accepted_before_wave=accepted, fault_wave=faults, clients=traces,
                               wave_failed_ns=time.monotonic_ns(), returncode_at_wave_failure=proc.poll())
            raise
    record_peaks(peaks, traces)
    return busy, timings


def measure(app, work, seconds, interval, sample_period, emit, diagnostics):
    env = standalone_environment()
    service = child([app, "--log-accept"], work, env, "terminate", diagnostics=diagnostics)
    with service as proc, ThreadPoolExecutor(LANES) as pool:
        ready = line(proc.stdout)
        if not re.fullmatch(rb"READY [1-9][0-9]*", ready):
            raise AssertionError(ready)
        address = ("127.0.0.1", int(ready.split()[1]))
        baseline = usage(proc, address[1])
        if baseline["established"]:
            raise AssertionError(("expected idle service", baseline))
        emit("ready", pid=proc.pid, port=address[1], idle=baseline)
        peaks = {}
        busy, _ = wave(pool, proc, address, 0, True, True, diagnostics, peaks)
        time.sleep(0.1)
        warm = usage(proc, address[1])
        if warm["established"]:
            raise AssertionError(("expected idle warm service", warm))
        accepted = LANES
        failed = 2
        emit("warm", accepted=accepted, expected_failures=failed, busy=busy, idle=warm, phase_peaks=peaks)
        peaks = {}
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
            busy, times = wave(pool, proc, address, accepted, sample, sample, diagnostics, peaks)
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
                     busy=busy, idle=idle, phase_peaks=peaks, max_wave_gap_s=round(worst_gap, 4),
                     latency_ms={k: dict(count=len(v), **percentiles(v)) for k, v in series.items()})
                peaks = {}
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
             idle=usage(proc, address[1]), latency_ms=remaining, phase_peaks=peaks)
        with ExitStack() as stack:
            traces = [dict(connection=accepted + i, kind="stop") for i in range(1, LANES + 1)]
            clients = admitted(stack, proc, address, traces)
            for sock in clients:
                sock.sendall(b"pending")
            send(proc, "terminate")
            out, err = proc.communicate(timeout=15)
            expected = f"STOP {accepted + LANES} {failed + LANES}".encode()
            if proc.returncode != 0 or out.splitlines() != [expected] or err:
                raise AssertionError((proc.returncode, out, err, expected))
            for sock in clients:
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


def reuse_build(directory, app, revision, hashes):
    """Use only the first build record. Never inherit prior measurements."""
    with (directory / "samples.jsonl").open("rb") as log:
        row = json.loads(log.readline(), object_pairs_hook=unique_fields)
    check_build(row)
    if row["event"] != "build" or row.get("prebuilt") or row["revision"] != revision:
        raise ValueError("expected the original build record for the requested revision")
    if row["inputs"] != hashes or row["machine"] != platform.machine() or not row["platform"].startswith("Linux-"):
        raise ValueError("countd sources, lock or target differ from the recorded build")
    shutil.copy2(directory / "countd", app)
    if sha(app) != row["app_sha256"]:
        raise ValueError("countd binary differs from the recorded build")
    return dict(prebuilt=True, runner_sha256=sha(Path(__file__)), built_utc=timestamp(row),
                build_platform=row["platform"], build_sampler_sha256=row["sampler_sha256"],
                bit_sha256=row["bit_sha256"], native_compiler=row["native_compiler"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("--exe", type=Path)
    source.add_argument("--reuse-build", type=Path, metavar="DIR",
                        help="copy countd from an original measurement with matching sources and digest")
    ap.add_argument("--source-revision", required=True, help="full Git SHA used for the compiler and project")
    output = ap.add_mutually_exclusive_group(required=True)
    output.add_argument("--output", type=Path, help="new directory for binary, source manifest and JSONL evidence")
    output.add_argument("--run-id", help="new named measurement under the user's persistent state directory")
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
    try:
        work = run_directory(args.run_id) if args.run_id is not None else args.output.resolve()
        work.mkdir(mode=0o700, parents=True, exist_ok=False)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    app = work / "countd"
    env = dict(os.environ, SUNBIT_HOME=str(work/"cache"), GOOSE_HOME=str(work/"cache"))
    project = PROJECT / "bit.project"
    hashes = {p: sha(PROJECT / p) for p in ("main.goose", "bit.project", "bit.lock")}
    with (work / "samples.jsonl").open("x", encoding="utf-8", buffering=1) as log:
        if args.run_id is not None:
            import fcntl
            # The kernel releases the lock even if the sampler cannot write
            # an error record. The workload and its children never inherit it.
            fcntl.flock(log, fcntl.LOCK_EX)
            print(work / "samples.jsonl", flush=True)

        def emit(event, **values):
            stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            if args.run_id is not None and log.tell() == 0:
                values["run_id"] = args.run_id
            log.write(json.dumps(dict(event=event, utc=stamp, **values), separators=(",", ":")) + "\n")
            log.flush()
            os.fsync(log.fileno())
        diagnostics = {}
        try:
            if args.reuse_build:
                build = reuse_build(args.reuse_build, app, args.source_revision, hashes)
            else:
                bit = args.exe.resolve()
                subprocess.run([bit, "build", "-O2", "--locked", "--offline", "--project", project, "-o", app],
                               cwd=work, env=env, check=True, timeout=180)
                compiler = subprocess.check_output([bit, "toolchain"], cwd=work, env=env,
                                                   text=True, timeout=30).splitlines()[0].strip()
                build = dict(bit_sha256=sha(bit), native_compiler=compiler)
            if any(sha(PROJECT / p) != expected for p, expected in hashes.items()):
                raise AssertionError("the workload source or lock changed during the build")
            emit("build", revision=args.source_revision, app_sha256=sha(app), **build,
                 sampler_sha256=sha(Path(__file__)), inputs=hashes, platform=platform.platform(),
                 machine=platform.machine(), python=platform.python_version(), optimization="-O2",
                 clients=LANES, duration_s=args.seconds, wave_s=args.wave_seconds, sample_s=args.sample_seconds)
            measure(app, work, args.seconds, args.wave_seconds, args.sample_seconds, emit, diagnostics)
        except BaseException as exc:
            emit("error", detail=repr(exc), **diagnostics)
            raise


if __name__ == "__main__":
    main()
