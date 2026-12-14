"""Measure HTTP/1.1 parser throughput and per-process peak memory with locked local sources."""
import argparse
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import toolchain as tc


def measure(bit, runs, work):
    env = dict(os.environ, SUNBIT_HOME=str(work / "home"))
    env.pop("SUNBIT_CACHE_DIR", None)
    for name in ("http1", "httpread"):
        shutil.copytree(REPO / "examples" / name, work / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    demo = work / "httpread"
    shutil.copyfile(HERE / "measure.goose", demo / "main.goose")
    flags = ["-O2", "--offline", "--locked", "--project", demo / "bit.project"]
    app = work / ("parse" + tc.EXE_SUFFIX)
    subprocess.run([bit, "build", *flags, "-o", app], check=True, env=env)
    block = bytes(range(256)) * 16
    fixed = b"HTTP/1.1 200 OK\r\nContent-Length: 65536\r\n\r\n" + block * 16
    chunked = (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
               + (b"1000\r\n" + block + b"\r\n") * 16 + b"0\r\n\r\n")
    path = work / "response.http"
    print("backend framing bytes/feed median-wire-MiB/s peak-MiB", flush=True)
    for label, data in (("length", fixed), ("chunked", chunked)):
        path.write_bytes(data)
        for width, rounds in ((len(data), 256), (4096, 256), (1, 8)):
            for backend, exe, args in (("native", app, []), ("JIT", bit, ["run", *flags, "--"])):
                speeds, peaks = [], []
                for i in range(runs + 1):
                    result = tc.run_measured(exe, [*args, path, width, rounds], output_dir=work, env=env)
                    if result.code or result.err:
                        raise RuntimeError(result)
                    count, ns = map(int, result.out.split())
                    if count != rounds * len(data) or ns <= 0:
                        raise RuntimeError(result.out)
                    if i:
                        speeds.append(count * 1e9 / (ns * 1024**2))
                        peaks.append(result.peak / 1024**2)
                print(backend, label, width, f"{median(speeds):.2f}", f"{max(peaks):.2f}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    with TemporaryDirectory(prefix="http1 bench ") as tmp:
        measure(args.exe.resolve(), args.runs, Path(tmp))
