"""Measure first-request latency and peak resident memory of a fresh getjson process."""
import argparse
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "test")]
import toolchain as tc
from getjson_cli import DOC, EXPECTED, TARGET, chunks, fixed, peer, prepare
from release_target import standalone_environment


def measure(bit, backend, runs, root):
    app, flags, env = prepare(ROOT / "examples", backend, root)
    exe = app / ("getjson" + tc.EXE_SUFFIX)
    subprocess.run([bit, "build", "-O2", *flags, "-o", exe], env=env, check=True, cwd=root)
    variants = [("native", exe, [], standalone_environment()), ("JIT", bit, ["run", "-O2", *flags, "--"], env)]
    for kind, payload in (("length", fixed()), ("chunked", chunks(DOC))):
        samples = {name: [] for name, *_ in variants}
        for i in range(runs):
            for name, program, args, runtime in variants[::1 if i % 2 == 0 else -1]:
                with peer(root, payload) as port:
                    argv = [*args, "localhost", port, root / "ca.pem", TARGET, "id"]
                    result = tc.run_measured(program, argv, env=runtime, output_dir=root)
                    if result.code or result.err or result.out != EXPECTED.decode().strip():
                        raise RuntimeError(result)
                    samples[name].append(result)
        for name, results in samples.items():
            print(f"{kind} {name} runs={runs} body={len(DOC)} wire={len(payload)} "
                  f"median={median(r.ms for r in results):.2f} ms max_RSS={max(r.peak for r in results)/1048576:.2f} MiB",
                  flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    with TemporaryDirectory(prefix="getjson first ") as tmp:
        measure(args.exe.resolve(), args.backend.resolve(), args.runs, Path(tmp))
