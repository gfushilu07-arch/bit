"""Compare the old and new countctl clients with one compiler, stdlib, server and input."""
import argparse
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "bench/coroutine_counter"))
from countd_service import server
from frame_sizes import frame_sizes


def compare(bit, revision, runs, clang):
    with tempfile.TemporaryDirectory(prefix="countctl-") as temp:
        root = Path(temp)
        before = root / "before.goose"
        before.write_bytes(subprocess.check_output(
            ["git", "show", f"{revision}:examples/countctl/main.goose"], cwd=ROOT))
        data = root / "input.bin"
        data.write_bytes(bytes(range(256)) * 256)
        service = root / ("countd" + bit.suffix)
        subprocess.run([bit, "build", "--offline", "-O2", ROOT / "examples/countd/main.goose",
                        "-o", service], check=True)
        commands = {}
        for label, source in (("before", before.resolve()), ("after", ROOT / "examples/countctl/main.goose")):
            frames = frame_sizes(bit, clang, source, root / (label + ".c"))
            print(label, "bytes", {name: size for _, name, size in frames}, flush=True)
            dest = root / (label + bit.suffix)
            subprocess.run([bit, "build", "--offline", "-O2", source, "-o", dest], check=True)
            commands[label + " native"] = [dest]
            commands[label + " JIT"] = [bit, "run", "--offline", "-O2", source, "--"]

        times = {key: [] for key in commands}
        count = len(commands) * (runs + 1)
        with server([service, str(count)], root, os.environ) as (proc, addr):
            for i in range(runs + 1):
                for key in (commands if i % 2 == 0 else reversed(commands)):
                    start = time.perf_counter_ns()
                    result = subprocess.run([*commands[key], str(addr[1]), data], cwd=root,
                                            capture_output=True, timeout=30)
                    elapsed = (time.perf_counter_ns() - start) / 1e6
                    if result.returncode or result.stderr or result.stdout.splitlines() != [b"65536"]:
                        raise RuntimeError((key, result))
                    if i:
                        times[key].append(elapsed)
            out, err = proc.communicate(timeout=15)
            if proc.returncode or err or out.splitlines() != [f"STOP {count} 0".encode()]:
                raise RuntimeError((proc.returncode, out, err))
        for key, samples in times.items():
            print(f"{key}: median {statistics.median(samples):.3f} ms over {runs} processes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--before", default="16c9737f")
    parser.add_argument("--runs", type=int, default=11)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("at least one measured run is required")
    compare(args.exe.resolve(), args.before, args.runs, args.clang)
