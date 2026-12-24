"""Replay an SDK build's C commands separately, outside the end-to-end benchmark."""
import argparse
import json
from pathlib import Path
import shlex
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from measure import CC, Project, digest, prepare
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app_size"))
from probe import build_args, build_trace, bundled, commands, replay_trace
from runner import require, timed


def measure(bit, root, rounds):
    prepare(root)
    app = Project("bit", "countd", root, bit, "release")
    argv = [bit, *build_args(), "-o", app.exe]
    trace = build_trace(argv, app.cwd, app.env)
    require(bundled(trace), "expected an empty-cache SDK runtime hit")
    runtime, link = commands(replay_trace(trace, argv, app.cwd, app.env))
    probe, = [shlex.split(line) for line in trace.splitlines() if " -E " in line]
    require(all(cmd[0] == CC and "-O2" in cmd for cmd in (runtime, link, probe)), "unexpected compiler")
    main, = [Path(arg) for arg in link if arg.endswith("/main.c")]
    obj, = [Path(arg) for arg in link if arg.endswith("/goose_runtime.o")]
    # Keep both the SDK object and the original program intact.
    local, generated, split = root / "host.o", root / "app.o", root / "split"
    runtime[runtime.index("-o") + 1] = local
    link[link.index("-o") + 1] = split
    idx = link.index(str(main))
    compile_app = [arg for arg in link[:idx] if not arg.startswith("-Wl,")]
    compile_app += ["-c", main, "-o", generated]
    link[idx] = generated
    stages = dict(runtime_compile=runtime, sdk_preprocess=probe, app_compile=compile_app, app_link=link)
    rows = []
    for index in range(rounds + 1):
        row = {}
        for name, cmd in stages.items():
            start = perf_counter_ns()
            result = subprocess.run(cmd, cwd=app.cwd, env=app.env, capture_output=True, timeout=90)
            row[name] = perf_counter_ns() - start
            require(result.returncode == 0, (cmd, result.stderr))
        require(digest(local) == digest(obj), "host and SDK runtime object differ")
        if index:
            rows.append(row)
    for program in (app.exe, split):
        timed([program, "1"], root, app.env, requests=1)
    return dict(compiler_sha256=digest(bit), runtime_sha256=digest(obj), runtime_bytes=obj.stat().st_size,
                main_c_bytes=main.stat().st_size, rows_ns=rows,
                median_ms={name: median(r[name] for r in rows) / 1e6 for name in stages})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bit", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=6)
    args = parser.parse_args()
    require(sys.platform in ("linux", "darwin") and 1 <= args.rounds <= 100, "unsupported OS or round count")
    with TemporaryDirectory(prefix="bit phases ") as tmp:
        print(json.dumps(measure(args.bit.resolve(strict=True), Path(tmp).resolve(), args.rounds), indent=2))
