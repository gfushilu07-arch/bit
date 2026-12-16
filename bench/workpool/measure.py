"""Compare one resident worker to one thread per request on POSIX."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile


def measure(exe, db, data, kind, mode):
    with tempfile.TemporaryFile() as stdout:
        with subprocess.Popen([exe, db, data, kind, mode], stdout=stdout) as process:
            _, status, stats = os.wait4(process.pid, 0)
            process.returncode = os.waitstatus_to_exitcode(status)
            if process.returncode:
                raise RuntimeError((kind, mode, process.returncode))
        stdout.seek(0)
        lines = stdout.read().splitlines()
    if kind == "file" and lines.pop(0) != hashlib.sha256(data.read_bytes()).hexdigest().encode():
        raise AssertionError("incorrect digest")
    threads = int(lines[0])
    samples = sorted(json.loads(lines[1]))
    if len(samples) != 400 or threads != (1 if mode == "pool" else len(samples)):
        raise AssertionError((threads, len(samples)))
    return dict(threads=threads, p50_us=samples[199]/1000, p95_us=samples[379]/1000, p99_us=samples[395]/1000,
                cpu_ms=1000*(stats.ru_utime+stats.ru_stime),
                max_rss_bytes=stats.ru_maxrss*(1 if sys.platform == "darwin" else 1024))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    args = parser.parse_args()
    exe = args.app.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pool bench ") as tmp:
        data = Path(tmp) / "data"
        db = Path(tmp) / "input.sqlite"
        data.write_bytes(bytes(range(256)) * 32)
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("CREATE TABLE logstore_events(level BLOB, record TEXT NOT NULL)")
            con.execute("CREATE INDEX logstore_by_level ON logstore_events(level)")
            con.executemany("INSERT INTO logstore_events VALUES(?,?)", [(b"error", "{}")] * 2 + [(None, "{}")] * 256)
        for kind in ("sqlite", "file"):
            runs = {"once": [], "pool": []}
            for modes in (("once", "pool"), ("pool", "once")) * 2:
                for mode in modes:
                    runs[mode].append(measure(exe, db, data, kind, mode))
            for mode, records in runs.items():
                print(kind, mode, {k: round(statistics.median(r[k] for r in records), 2) for k in records[0]})


if __name__ == "__main__":
    main()
