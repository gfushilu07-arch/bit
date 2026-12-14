"""Measure local Git index, author and consumer work separately, with real signed reviews."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from registry_lab import Registry, size
from registry_https import fixture
from check_registry import snapshot


def sample_peak(folder, stop, result):
    while not stop.is_set():
        total = 0
        for directory, _, files in os.walk(folder):
            for name in files:
                try:
                    total += (Path(directory) / name).stat().st_size
                except FileNotFoundError:
                    pass
        result[0] = max(total, result[0])
        stop.wait(0.01)


def exercise(bit, work, server, count, repeats):
    lab = Registry(bit, work, server, padding=count - 1)
    oid = lab.author("packindex", "1.4.0")
    proposal = lab.prepare("packindex", "1.4.0", oid)
    head = proposal[0]["proposal"]
    trace, scratch = work / "trace.jsonl", work / "temporary"
    scratch.mkdir()
    app = work / "app"
    app.mkdir()
    results = {}

    def measure(name, command, env, *, sample=False):
        trace.write_bytes(b"")
        server.transfers.clear()
        server.visits.clear()
        scope = dict(env, GIT_TRACE2_EVENT=trace.as_posix(), TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch))
        stop, peak = Event(), [0]
        if sample:
            thread = Thread(target=sample_peak, args=(scratch, stop, peak))
            thread.start()
        start = time.perf_counter_ns()
        try:
            proc = subprocess.run(command, cwd=app, env=scope, capture_output=True, timeout=180)
            elapsed = (time.perf_counter_ns() - start) / 1e6
        finally:
            if sample:
                stop.set()
                thread.join()
        assert proc.returncode == 0, (command, proc.stderr[:600])
        starts = [e for e in map(json.loads, trace.read_bytes().splitlines()) if e["event"] == "start"]
        row = dict(ms=round(elapsed, 3), git=sum("/" not in e["sid"] for e in starts),
                   requests=len(server.visits), indexBytes=0, sourceBytes=0)
        for repo, _, length in server.transfers:
            assert repo in ("index.git", "gitee.git", "packindex.git")
            row["sourceBytes" if repo == "packindex.git" else "indexBytes"] += length
        if sample:
            assert peak[0] and not list(scratch.iterdir())
            row["peakTempBytes"] = peak[0]
        expected = {
            "coldSearch": {lab.index.name, lab.copies[0].name},
            "hotSearch": {lab.index.name},
            "offlineSearch": set(),
            "fetch": {"packindex.git"},
            "hotCheck": set(),
        }
        if name in expected:
            assert set(server.visits) == expected[name], (name, server.visits)
        if name not in ("apply", "fetch"):
            assert not row["sourceBytes"]
        if name == "fetch":
            assert row["sourceBytes"] and not row["indexBytes"]
        results.setdefault(name, []).append(row)
        return proc.stdout

    for _ in range(repeats):
        assert json.loads(measure("review", lab.writer(proposal), server.env))["status"] == "reviewed"
    applied = measure("apply", lab.writer(proposal, apply=True), server.env, sample=True)
    assert json.loads(applied)["main"] == head and results["apply"][0]["sourceBytes"]
    backup = work / "index.bundle"
    start = time.perf_counter()
    report = lab.sync(head, backup)
    sync_ms = round((time.perf_counter() - start) * 1000, 3)
    assert report["releases"] == count
    lab.check_inventory(oid)
    (app / "main.goose").write_text("import packindex;\nfn main() {}\n")
    (app / "bit.project").write_text('format=2; name="app"; entry="main.goose";\n'
        f'registries=[["team","{lab.url}"]]; releases=[["packindex","team","1.4.0"]];\n')
    seed = lab.client("seed")
    server.run(bit, "lock", cwd=app, scope=seed)
    lock = (app / "bit.lock").read_bytes()
    search = [bit, "search", "pkg", "--index", lab.url, "--json"]
    for i in range(repeats):
        env = lab.client(f"index-{i}")
        doc = json.loads(measure("coldSearch", search, env))
        assert doc["indexCommit"] == head and doc["truncated"] and len(doc["results"]) == 10
        assert json.loads(measure("hotSearch", search, env)) == doc
        assert json.loads(measure("offlineSearch", [*search, "--offline"], env))["results"] == doc["results"]
        cache = Path(env["SUNBIT_CACHE_DIR"])
        store, = cache.glob("pkg/locked/*/*/index/" + head)
        assert (store / "shallow").is_file()
        cold = lab.client(f"source-{i}")
        measure("fetch", [bit, "fetch", "--locked"], cold)
        measure("hotCheck", [bit, "check", "--locked"], cold)
        assert (app / "bit.lock").read_bytes() == lock
    vendor = app / "vendor"
    server.run(bit, "vendor", "--locked", "--offline", cwd=app, scope=dict(seed, GIT_ALLOW_PROTOCOL=""))
    # A deliberately narrow prototype, never consulted by the real resolver.
    # For this dataset every name has one active release. Compare the same ten rows.
    derived = work / (head + ".db")
    for _ in range(repeats):
        derived.unlink(missing_ok=True)
        start = time.perf_counter()
        releases, yanks = snapshot(store, head)
        assert not yanks and len(releases) == count
        db = sqlite3.connect(derived)
        with db:
            db.execute("create table releases(name text primary key, version, url, fmt, oid) without rowid")
            db.executemany("insert into releases values(?,?,?,?,?)",
                           ((name, v, *record) for (name, v), record in releases.items()))
        db.close()
        results.setdefault("deriveMs", []).append(round((time.perf_counter() - start) * 1000, 3))
        start = time.perf_counter()
        db = sqlite3.connect(derived)
        rows = db.execute("select * from releases where name >= 'pkg' and name < 'pkh' order by name limit 10").fetchall()
        db.close()
        results.setdefault("derivedQueryMs", []).append(round((time.perf_counter() - start) * 1000, 3))
        assert rows == [(r["name"], r["version"], r["url"], r["objectFormat"], r["commit"]) for r in doc["results"]]
    return dict(records=count, head=head, source=oid, syncMs=sync_ms, bytes=dict(
        primary=size(lab.index), replicas=[size(p) for p in lab.copies], bundle=backup.stat().st_size,
        shallow=size(store), derived=derived.stat().st_size, sourceCache=size(Path(cold["SUNBIT_CACHE_DIR"])),
        vendor=size(vendor)), samples=results)


def validate(runs):
    assert len({run["source"] for run in runs}) == 1
    for query in ("coldSearch", "hotSearch", "offlineSearch"):
        starts = {row["git"] for run in runs for row in run["samples"][query]}
        assert len(starts) == 1 and min(starts) > 0, (query, starts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 10000])
    parser.add_argument("--repeat", type=int, default=3)
    opts = parser.parse_args()
    bit = opts.exe.resolve(strict=True)
    if opts.repeat < 1 or min(opts.sizes) < 12:
        parser.error("expected a positive repeat count and at least 12 rows")
    data = dict(platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                git=subprocess.check_output(["git", "version"], text=True).strip(),
                bit=subprocess.check_output([bit, "version"], text=True).strip(),
                nodeOnPath=bool(shutil.which("node")), repeat=opts.repeat, runs=[])
    for count in opts.sizes:
        print("Measuring", count, flush=True)
        with TemporaryDirectory(prefix="sunbit scale ") as tmp:
            work = Path(tmp).resolve()
            with fixture(work) as server:
                data["runs"].append(exercise(bit, work, server, count, opts.repeat))
    validate(data["runs"])
    # A failed larger run must not leave a partial report in place of the previous baseline.
    with TemporaryDirectory(dir=opts.output.parent) as tmp:
        report = Path(tmp) / "results.json"
        report.write_text(json.dumps(data, indent=2) + "\n")
        report.replace(opts.output)
