"""Compare locked offline checks on identical, pre-fetched Git packages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def compare(previous, candidate, work):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GOOSE_", "SUNBIT_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               SUNBIT_HOME=str(work / "cache"))

    def run(cwd, *args, timeout=180, **extra):
        return subprocess.check_output(args, cwd=cwd, env={**env, **extra}, timeout=timeout)

    tools = {"previous": previous, "candidate": candidate}
    versions = {k: run(work, bit, "version").decode().strip() for k, bit in tools.items()}
    # Renaming the executable changes the driver and its home variable.
    if not all(v.startswith(("bit lang ", "Sunbit ")) for v in versions.values()):
        raise ValueError("Keep both executables named bit or bit.exe in separate directories")

    def git(repo, *args):
        return run(repo, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.org",
                   *args, timeout=600)

    def package(name, child=None, files=0):
        repo = work / name
        repo.mkdir()
        git(repo, "init", "-q", "--object-format=sha1")
        if child:
            git(repo, "submodule", "add", "-q", child[1], "sub")
        for i in range(files):
            (repo / f"item{i}").write_bytes(str(i).encode())
        (repo / f"{name}.goose").write_text(f"namespace {name};\nfn value() -> i64 {{ return 1; }}\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "package")
        return [name, repo.as_uri(), git(repo, "rev-parse", "HEAD").decode().strip()]

    def measure(case, deps):
        app = work / case
        app.mkdir()
        (app / "bit.project").write_text('format = 1; name = "app"; entry = "main.goose";\n'
                                         f'git = {json.dumps(deps)};\n')
        imports = "".join(f"import {name};\n" for name, _, _ in deps)
        total = " + ".join(f"{name}::value()" for name, _, _ in deps)
        (app / "main.goose").write_text(imports + f"fn main() {{ print({total}); }}\n")
        run(app, previous, "lock", timeout=600)
        lock = (app / "bit.lock").read_bytes()
        assert len(json.loads(lock)["packages"]) == len(deps)
        rows = {label: {"ms": []} for label in tools}
        flags = ("check", "--locked", "--offline")
        for trial in range(8):
            for label in (tools if trial % 2 == 0 else reversed(tools)):
                start = perf_counter_ns()
                run(app, tools[label], *flags)
                elapsed = (perf_counter_ns() - start) / 1e6
                if trial:  # One untimed warm-up for each binary.
                    rows[label]["ms"].append(round(elapsed, 3))
        for label, bit in tools.items():
            trace = app / (label + ".jsonl")
            run(app, bit, *flags, GIT_TRACE2_EVENT=trace.as_posix())
            events = map(json.loads, trace.read_bytes().splitlines())
            calls = sum(e["event"] == "start" and "/" not in e["sid"] for e in events)
            assert calls > 0
            rows[label].update(median_ms=median(rows[label]["ms"]), git_calls=calls)
        assert (app / "bit.lock").read_bytes() == lock
        result = dict(case=case, **rows)
        # Keep completed measurements if a later fixture fails. Stdout
        # remains a single JSON document for machine consumption.
        print(json.dumps(result), file=sys.stderr, flush=True)
        return result

    ordinary = [package(f"dep{i}") for i in range(32)]
    rows = [measure(f"ordinary-{n}", ordinary[:n]) for n in (1, 8, 32)]
    rows.append(measure("large-4096", [package("large", files=4096)]))
    rows.append(measure("nested", [package("outer", package("middle", package("leaf")))]))
    return dict(platform=platform.platform(), git=run(work, "git", "--version").decode().strip(),
                **versions, sha256={k: hashlib.sha256(bit.read_bytes()).hexdigest() for k, bit in tools.items()},
                rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = compare(args.previous.resolve(), args.candidate.resolve(), Path(tmp).resolve())
    print(json.dumps(result, indent=2))
