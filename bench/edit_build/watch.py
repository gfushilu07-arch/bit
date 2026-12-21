"""Compare save-to-diagnostic and save-to-completion latency on copies of logq."""
import argparse
import hashlib
import json
import os
import platform
import queue
import re
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

COMMANDS = {"manual": ["check", "--locked", "--offline"],
            "watch": ["dev", "--check", "--locked", "--offline"]}
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "logq"
STATS = (rb"bit dev: scans=(\d+) scan_us=(\d+) cpu_us=(\d+) elapsed_ms=(\d+) "
         rb"idle_us=(\d+) idle_cpu_us=(\d+)")
CLOCK = time.monotonic_ns
TIMEOUT = 30


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Process:
    """Timestamp complete lines on the pipe reader, even across several saves."""

    def __init__(self, exe, mode, root, env):
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" and mode == "watch" else 0
        self.lines = queue.Queue()
        self.child = subprocess.Popen([exe, *COMMANDS[mode]], cwd=root, env=env, creationflags=flags,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.reader = threading.Thread(target=self.read)
        self.reader.start()

    def read(self):
        with self.child.stdout as stream:
            while True:
                line = stream.readline()
                self.lines.put((CLOCK(), line))
                if not line:
                    return

    def next_line(self, start):
        remaining = TIMEOUT - (CLOCK() - start) / 1e9
        try:
            stamp, raw = self.lines.get(timeout=max(0, remaining))
        except queue.Empty:
            raise TimeoutError(self.child.args) from None
        require(0 <= stamp - start <= TIMEOUT * 10**9, f"stale or late event: {raw!r}")
        return stamp - start, raw.rstrip(b"\r\n") if raw else None

    def close(self):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(timeout=TIMEOUT)
        self.reader.join(timeout=TIMEOUT)
        require(not self.reader.is_alive(), "output reader did not exit")

    def stop(self):
        start = CLOCK()
        self.child.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        _, line = self.next_line(start)
        match = re.fullmatch(STATS, line or b"")
        require(match, f"missing scan summary or extra check: {line!r}")
        require(self.next_line(start)[1] is None, "extra watcher output")
        require(self.child.wait(timeout=TIMEOUT) == 0, "watcher failed on interrupt")
        stats = dict(zip(("scans", "scan_us", "cpu_us", "elapsed_ms", "idle_us", "idle_cpu_us"),
                         map(int, match.groups())))
        require(stats["scans"] and stats["idle_us"], "missing idle observations")
        stats["idle_cpu_pct"] = round(100 * stats["idle_cpu_us"] / stats["idle_us"], 4)
        stats["mean_scan_us"] = round(stats["scan_us"] / stats["scans"], 3)
        return stats


def observe(proc, watch, start, marker):
    first = None
    if watch:
        _, line = proc.next_line(start)
        require(line == b"bit dev: checking", f"expected check start, got {line!r}")
    while True:
        elapsed, line = proc.next_line(start)
        if watch and line in (b"bit dev: ok", b"bit dev: failed"):
            require(line == (b"bit dev: failed" if marker else b"bit dev: ok"), f"unexpected {line!r}")
            break
        if line is None:
            require(not watch, "watcher exited before reporting result")
            code = proc.child.wait(timeout=TIMEOUT)
            elapsed = CLOCK() - start
            require(code == int(bool(marker)), f"manual check exited with {code}")
            break
        if first is None:
            expected = b": error: unknown function: " + marker
            require(marker and b"main.goose:" in line and line.endswith(expected), f"wrong diagnostic: {line!r}")
            first = elapsed
        else:
            require(b": error:" not in line and not line.startswith(b"bit dev:"), f"extra event: {line!r}")
    require(bool(marker) == (first is not None), "missing diagnostic")
    return first, elapsed


def measure(exe, base, rounds):
    files = {p.name: p.read_bytes() for p in EXAMPLE.iterdir()
             if p.suffix == ".goose" or p.name in ("bit.project", "bit.lock")}
    original = files["main.goose"]
    anchor = b"let argv = args();"
    require(original.count(anchor) == 1, "logq edit location changed")
    projects = {}
    for mode in COMMANDS:
        root = base / mode / "日志 查询"
        root.mkdir(parents=True)
        for name, data in files.items():
            (root / name).write_bytes(data)
        env = {**os.environ, "SUNBIT_HOME": str(root.parent / "cache"), "NO_COLOR": "1",
               "CCACHE_DISABLE": "1", "GIT_ALLOW_PROTOCOL": ""}
        for key in ("SUNBIT_CACHE_DIR", "CLICOLOR_FORCE", "GOOSE_STDLIB"):
            env.pop(key, None)
        projects[mode] = root, env

    watcher = None

    def check(mode, marker=b"", *, initial=False):
        nonlocal watcher
        root, env = projects[mode]
        watch = mode == "watch"
        source = original.replace(anchor, anchor + b" " + marker + b"();") if marker else original
        if not initial:
            tmp = root / "save.tmp"
            tmp.write_bytes(source)
            deadline = time.monotonic() + 2
            while True:
                try:
                    tmp.replace(root / "main.goose")
                    break
                except PermissionError:
                    if os.name != "nt" or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.005)
        start = CLOCK()
        if watch:
            if initial:
                watcher = Process(exe, mode, root, env)
            sample = observe(watcher, watch, start, marker)
        else:
            proc = Process(exe, mode, root, env)
            try:
                sample = observe(proc, watch, start, marker)
            finally:
                proc.close()
        for name, expected in files.items():
            require((root / name).read_bytes() == (source if name == "main.goose" else expected),
                    f"unexpected change to {name}")
        return sample

    def pair(index):
        marker = f"edit_build_missing_{index:03d}".encode()
        row = {}
        for mode in (reversed(COMMANDS) if index % 2 else COMMANDS):
            first, failed = check(mode, marker)
            _, repaired = check(mode)
            row[mode] = [first, failed, repaired]
        return row

    try:
        initial = {mode: check(mode, initial=True)[1] for mode in COMMANDS}
        warmup = pair(0)
        time.sleep(2)
        rows = [pair(i) for i in range(1, rounds + 1)]
        stats = watcher.stop()
    finally:
        if watcher:
            watcher.close()
    return {"input_sha256": {name: digest(files[name]) for name in sorted(files)},
            "initial_ns": initial, "warmup_ns": warmup, "samples_ns": rows, "watch_stats": stats}


def summary(rows):
    def stats(values):
        return {"median_ns": statistics.median(values), "p95_ns": sorted(values)[(95 * len(values) - 1) // 100]}
    return {mode: [stats(column) for column in zip(*(row[mode] for row in rows))] for mode in COMMANDS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not args.console:
        # SSH and CI may have no console to deliver a targeted CTRL_BREAK.
        child = subprocess.run([sys.executable, "-I", "-B", __file__, *sys.argv[1:], "--console"],
                               creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True)
        sys.stdout.buffer.write(child.stdout)
        sys.stderr.buffer.write(child.stderr)
        raise SystemExit(child.returncode)
    if args.rounds < 1 or args.output.exists():
        parser.error("use positive rounds and a new output file")
    exe = args.exe.resolve(strict=True)
    result = {"format": 1, "project": "examples/logq", "commands": COMMANDS,
              "platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count(),
              "python": platform.python_version(), "exe_sha256": digest(exe.read_bytes()),
              "version": subprocess.check_output([exe, "version"], timeout=TIMEOUT).decode().strip(),
              "columns": ["first_error", "failed_check", "repaired_check"],
              "order": "odd pairs watch first, even pairs manual first"}
    with TemporaryDirectory() as tmp:
        result.update(measure(exe, Path(tmp), args.rounds))
    require(digest(exe.read_bytes()) == result["exe_sha256"], "compiler changed during benchmark")
    result["summary"] = summary(result["samples_ns"])
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    print(result["summary"], result["watch_stats"])


if __name__ == "__main__":
    main()
