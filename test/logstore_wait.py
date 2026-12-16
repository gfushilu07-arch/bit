"""Run the SQLite scheduling experiment and optionally measure two blocking workloads."""
import argparse
import hashlib
import time
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import statistics
import subprocess
import tempfile

from release_target import standalone_environment

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "bench/logstore_wait"
FLAGS = ["--locked", "--offline"]
EXPECTED = [
    b"inline: health after release",
    b"poll: health before release",
    b"event: health before release",
    b"lifecycle: released 7 reaped 5 discarded 2",
    b"Completed { Unit.Value }",
]


def run(cmd, cwd, env):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=120)
    if p.returncode or p.stderr:
        raise AssertionError((cmd, p.returncode, p.stdout[:500], p.stderr[:1500]))
    return p.stdout.splitlines()


def progress(cmd, db, source, work, env, measure_cpu):
    clock = time.monotonic_ns()
    before = os.times()
    lines = run([*cmd, db, source, "progress"], work, env)
    after = os.times()
    elapsed = (time.monotonic_ns() - clock) / 1e6
    if len(lines) != 32:
        raise AssertionError((cmd, lines[:3]))
    digest = hashlib.sha256(source.read_bytes()).hexdigest().encode()
    values = [(b"sqlite", b"2"), (b"file", digest)]
    delays = []
    for i, item in enumerate(lines):
        kind, result, ns = item.split()
        if (kind, result) != values[i % 2] or not ns.isdigit():
            raise AssertionError((cmd, i, item))
        delays.append(int(ns))
    # Includes process startup and the actual SQLite/digest work, not just
    # the first worker's 200 ms stall. No timing threshold in correctness CI.
    if measure_cpu:
        cpu_ms = (after.children_user + after.children_system - before.children_user - before.children_system) * 1000
        cpu = f", child CPU {cpu_ms:.2f} ms" if os.name == "posix" else ""
        print(f"progress: {elapsed:.2f} ms elapsed, median wake {statistics.median(delays)/1000:.2f} us{cpu}")


def measure(exe, db, source, work, env):
    # Alternate order to avoid giving the same implementation a warm cache.
    series = {(workload, wait): [] for workload in ("sqlite", "file") for wait in ("poll", "event")}
    for order in ("measure", "reverse") * 2:
        lines = run([exe, db, source, order], work, env)
        if len(lines) != 8:
            raise AssertionError(lines[:2])
        seen = set()
        for i in range(0, 8, 2):
            marker, kind, mode, *fields = lines[i].decode().split()
            idle, elapsed, peak, released, reaped = map(int, fields)
            latency = json.loads(lines[i + 1])
            key = kind, mode
            if (marker != "bench" or key not in series or key in seen or idle < 0 or elapsed <= 0
                    or peak != 1 or released != reaped or reaped != len(latency)
                    or reaped != 200 or min(latency) < 0 or (mode == "event" and idle)):
                raise AssertionError(lines[i])
            seen.add(key)
            series[key].append((idle, elapsed, peak, latency))
    print("native -O2 | median empty wakes / 100 ms | ops/s | P95 ms | P99 ms | peak queued | released | joined")
    for (kind, mode), runs in series.items():
        samples = sorted(t for _, _, _, latencies in runs for t in latencies)
        n = len(samples)
        rate = n * 1e9 / sum(row[1] for row in runs)
        p95, p99 = (samples[(n * p + 99) // 100 - 1] / 1e6 for p in (95, 99))
        idle = statistics.median(row[0] for row in runs)
        print(f"{kind} {mode} | {idle:g} | {rate:.1f} | {p95:.3f} | {p99:.3f} | 1 | {n} | {n}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--measure", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT, help="tree containing bench/ and examples/")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="sb wait ") as tmp:
        work = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
        env.update(SUNBIT_HOME=str(work / "cache"), SUNBIT_CACHE_DIR="", GIT_ALLOW_PROTOCOL="")
        standalone = standalone_environment()
        for name in (PROJECT, "examples/logstore/store", "examples/blobput/sqlite"):
            shutil.copytree(args.root / name, work / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        project = work / PROJECT
        lock = project / "bit.lock"
        original = lock.read_bytes()
        lock.unlink()
        run([bit, "lock", "--offline"], project, env)
        run([bit, "check", *FLAGS], project, env)
        data = work / "data.bin"
        data.write_bytes(bytes(range(256)) * 32)
        db = work / "events.db"
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("PRAGMA journal_mode=DELETE")
            con.execute("CREATE TABLE logstore_events(level BLOB, record TEXT NOT NULL)")
            con.execute("CREATE INDEX logstore_by_level ON logstore_events(level)")
            con.executemany("INSERT INTO logstore_events VALUES(?,?)",
                            [(b"error", '{"level":"error"}')] * 2 + [(None, "{}")] * 256)
        for opt in ("-O0", "-O2"):
            app = work / ("wait" + opt + bit.suffix)
            subprocess.run([bit, "build", opt, *FLAGS, "-o", app], cwd=project, env=env, check=True, timeout=180)
            for cmd, settings in (([bit, "run", opt, *FLAGS, "--"], env), ([app], standalone)):
                lines = run([*cmd, db, data], project, settings)
                if lines != EXPECTED:
                    raise AssertionError((cmd, lines))
                progress(cmd, db, data, project, settings, args.measure and cmd[0] == app)
            print(f"{opt} JIT and native: SQLite stall, ready task, queue bounds, cancellation and drain passed",
                  flush=True)
        if args.measure:
            measure(app, db, data, work, standalone)
        if lock.read_bytes() != original:
            raise AssertionError("offline build changed the project lock")
        with closing(sqlite3.connect(db, isolation_level=None, timeout=0)) as con:
            con.execute("BEGIN EXCLUSIVE")
            if con.execute("SELECT count(*) FROM logstore_events").fetchone() != (258,):
                raise AssertionError("read workload changed the input")


if __name__ == "__main__":
    main()
