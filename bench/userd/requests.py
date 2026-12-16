"""Bounded connection reuse for GET measurements. Build the native server before starting this script."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import http.client
import json
import math
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
import threading
import time

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test"))
from countd_stop import child, line
from release_target import standalone_environment


def measure(exe, root, clients, warm, rounds, per_connection=1):
    n = clients * (math.ceil(rounds / per_connection) + math.ceil(warm / per_connection)) + 1
    db = root / "users.sqlite"
    with child([exe, db, str(n)], root, standalone_environment(), "terminate") as proc:
        ready = line(proc.stdout).split()
        if ready[:1] != [b"READY"]:
            raise RuntimeError(ready)
        port = int(ready[1])
        host = psutil.Process(proc.pid)
        peak = dict(threads=0, rss_bytes=0, samples=0)
        stopped = threading.Event()

        def sample():
            while not stopped.is_set():
                try:
                    threads, rss = host.num_threads(), host.memory_info().rss
                except psutil.NoSuchProcess:
                    return
                peak.update(threads=max(threads, peak["threads"]), rss_bytes=max(rss, peak["rss_bytes"]),
                            samples=peak["samples"] + 1)
                stopped.wait(.002)

        def request(conn, create, close):
            conn.request("POST" if create else "GET", "/users" if create else "/users/1",
                         b'{"id":1,"name":"bench"}' if create else None,
                         {"Connection": "close" if close else "keep-alive", "Content-Type": "application/json"})
            reply = conn.getresponse()
            body = reply.read()
            if (reply.status != (201 if create else 200) or body != b'{"id":1,"name":"bench","version":1}'
                    or reply.will_close != close):
                raise AssertionError((reply.status, body, reply.will_close))

        def batch(size):
            barrier = threading.Barrier(clients)

            def reader(_):
                barrier.wait(timeout=10)
                durations = []
                for start in range(0, size, per_connection):
                    count = min(per_connection, size - start)
                    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=8)) as conn:
                        for i in range(count):
                            started = time.perf_counter_ns()
                            request(conn, False, i + 1 == count)
                            durations.append((time.perf_counter_ns() - started) / 1e6)
                return durations

            return [d for one in pool.map(reader, range(clients)) for d in one]

        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=8)) as conn:
            request(conn, True, True)
        with ThreadPoolExecutor(max_workers=clients) as pool:
            batch(warm)
            sampler = threading.Thread(target=sample)
            sampler.start()
            try:
                start = time.perf_counter_ns()
                samples = batch(rounds)
                last = time.perf_counter_ns()
                out, err = proc.communicate(timeout=10)
                end = time.perf_counter_ns()
            finally:
                stopped.set()
                sampler.join(timeout=5)
        fields = out.split()
        if proc.returncode or err or fields[:1] != [b"STOP"] or not peak["samples"] or sampler.is_alive():
            raise AssertionError((out, err, proc.returncode, peak))
        accepted, finished, started, reaped, dropped, sockets, workers = map(int, fields[1:])
        if accepted != n or finished != n or started != reaped or started != clients * (warm + rounds) + 1 or dropped:
            raise AssertionError(fields)
    with closing(sqlite3.connect(db)) as con:
        if con.execute("SELECT * FROM users").fetchall() != [(1, "bench", 1)]:
            raise AssertionError("database drift")
    samples.sort()
    return dict(peak, qps=round(len(samples) * 1e9 / (last - start), 1),
                latency_ms={f"p{p}": round(samples[math.ceil(p * len(samples) / 100) - 1], 3)
                            for p in (50, 95, 99)}, exit_ms=round((end - last) / 1e6, 3),
                connections=n, peak_clients=sockets, peak_jobs=workers, jobs=started)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", type=Path, required=True)
    p.add_argument("--clients", type=int, default=2)
    p.add_argument("--warm", type=int, default=25)
    p.add_argument("--rounds", type=int, default=300)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--per-connection", type=int, choices=range(1, 17), default=1)
    a = p.parse_args()
    exe = a.server.resolve(strict=True)
    if min(a.clients, a.warm, a.rounds, a.repeats) < 1:
        p.error("counts must be positive")
    results = []
    for _ in range(a.repeats):
        with tempfile.TemporaryDirectory(prefix="userd bench ") as tmp:
            results.append(measure(exe, Path(tmp), a.clients, a.warm, a.rounds, a.per_connection))
    print(json.dumps(dict(server_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),
                          platform=platform.platform(), python=platform.python_version(), psutil=psutil.__version__,
                          clients=a.clients, per_connection=a.per_connection, warm_per_client=a.warm, requests_per_client=a.rounds, runs=results)))
