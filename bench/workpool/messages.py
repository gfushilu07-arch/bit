"""Compare workpool request representations in a locked copy of userd (macOS/Linux)."""
import argparse
import itertools
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test"))
from user_contract import EXAMPLES, FLAGS, PROJECTS

MODES = ("fixed", "owned", "image")
NAMES = ("A李", "x" * 128)


def project_locks(root):
    return {p.relative_to(root): p.read_bytes()
            for project in PROJECTS for p in (root / project).rglob("bit.lock")}


def check_layouts(sizes):
    if len({reply for _, reply in sizes.values()}) != 1:
        raise AssertionError("comparison requires a common reply")
    for mode in MODES:
        # Only the owned request varies, by exactly the encoded name length.
        overhead = {sizes[mode, name][0] - (len(name.encode()) if mode == "owned" else 0)
                    for name in NAMES}
        if len(overhead) != 1 or min(overhead) <= 0:
            raise AssertionError(("inconsistent request layout", mode, overhead))


def wait_for_stats(proc):
    try:
        deadline = time.monotonic() + 30
        while True:
            pid, status, stats = os.wait4(proc.pid, os.WNOHANG)
            if pid:
                proc.returncode = os.waitstatus_to_exitcode(status)
                if proc.returncode:
                    raise subprocess.CalledProcessError(proc.returncode, proc.args)
                return stats
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(proc.args, 30)
            time.sleep(0.01)
    finally:
        # Popen.__exit__ alone may leave a running child on KeyboardInterrupt.
        if proc.returncode is None:
            proc.kill()
            proc.wait()


def measure(cmd, env, mode, name):
    body = json.dumps(dict(name=name, version=1), separators=(",", ":"))
    with tempfile.TemporaryFile() as stdout:
        with subprocess.Popen([*cmd, mode, body], env=env, stdout=stdout) as proc:
            stats = wait_for_stats(proc)
        stdout.seek(0)
        header, raw = stdout.read().splitlines()
    length, request, reply, elapsed = map(int, header.split())
    samples = json.loads(raw)
    if not isinstance(samples, list) or not all(type(x) is int for x in samples):
        raise AssertionError("expected integer latency samples")
    if (length != len(name.encode()) or min(request, reply, elapsed) <= 0 or
            len(samples) != 4000 or min(samples) < 0 or not 0 < sum(samples) <= elapsed):
        raise AssertionError((header, len(samples)))
    samples.sort()
    # One in flight. The receiver frees each node before queuing the next.
    return dict(request=request, reply=reply, peak_payload=max(request, reply),
                queue_copy_bytes=2 * (request + reply),
                p50_us=samples[1999] / 1000, p95_us=samples[3799] / 1000,
                round_trips_s=len(samples) * 1e9 / elapsed,
                peak_rss_bytes=stats.ru_maxrss * (1 if sys.platform == "darwin" else 1024))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--verify", action="store_true", help="also verify JIT -O0/-O2 and native -O0")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pool messages ") as tmp:
        root = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
        env.update(SUNBIT_HOME=str(root / "home"), GIT_ALLOW_PROTOCOL="")
        for name in PROJECTS:
            shutil.copytree(EXAMPLES / name, root / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        locks = project_locks(root)
        project = root / "userd" / "bit.project"
        shutil.copyfile(HERE / "messages.goose", project.with_name("main.goose"))
        flags = ["--project", project, *FLAGS]
        app = root / "messages"
        sizes = {}

        def check_locks():
            if project_locks(root) != locks:
                raise AssertionError("locked benchmark changed a dependency lock")

        def build(opt):
            subprocess.run([bit, "build", *flags, opt, "-o", app], env=env, check=True,
                           stdout=sys.stderr, timeout=180)
            check_locks()

        def run(cmd, mode, name):
            row = measure(cmd, env, mode, name)
            size = row["request"], row["reply"]
            if sizes.setdefault((mode, name), size) != size:
                raise AssertionError(("inconsistent layout", mode, name, size))
            return row

        if args.verify:
            build("-O0")
            for cmd in ([app], [bit, "run", *flags, "-O0", "--"], [bit, "run", *flags, "-O2", "--"]):
                for mode, name in itertools.product(MODES, NAMES):
                    run(cmd, mode, name)
        build("-O2")
        results = []
        for name in NAMES:
            rows = {mode: [] for mode in MODES}
            for order in itertools.permutations(MODES):
                for mode in order:
                    rows[mode].append(run([app], mode, name))
            for mode, records in rows.items():
                metrics = {k: round(statistics.median(r[k] for r in records), 2) for k in records[0]}
                results.append(dict(name_bytes=len(name.encode()), mode=mode, **metrics))
        check_layouts(sizes)
        check_locks()
        for row in results:
            print(json.dumps(row))


if __name__ == "__main__":
    main()
