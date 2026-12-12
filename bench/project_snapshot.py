"""Compare the same experimental bit with ordinary and explicitly upgraded locks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter_ns

from snapshot import discard, prepare


def isolated(work):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GOOSE_", "SUNBIT_"))}
    return dict(env, GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR=str(work / "cache"))


def hide_git(env, work):
    if os.name == "nt":
        path = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                               if p and not shutil.which("git", path=p))
    else:
        tools = work / "tools"
        tools.mkdir()
        for tool in ("cc", "c++", "gcc", "g++", "clang", "clang++", "ld", "as", "ar", "xcrun",
                     "xcode-select", "dsymutil", "nm", "strip", "uname", "lipo", "codesign"):
            if location := shutil.which(tool, path=os.defpath):
                (tools / tool).symlink_to(location)
        path = str(tools)
    assert not shutil.which("git", path=path)
    return dict(env, PATH=path, GIT_ALLOW_PROTOCOL="", GIT_TRACE2_EVENT=(work / "trace").as_posix())


def run(env, root, *args, error=None, timeout=180):
    proc = subprocess.run(args, cwd=root, env=env, timeout=timeout, capture_output=True)
    assert proc.returncode == (1 if error else 0), (args, proc.returncode, proc.stdout, proc.stderr)
    if error:
        assert error in proc.stderr, (error, proc.stderr)
    return proc.stdout


def git(env, repo, *args):
    return run(env, repo, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.org",
               *args, timeout=600).decode().strip()


def package(env, work, name, files=0, child=None, native=False, unusual=False, algorithm="sha1"):
    repo = work / name
    repo.mkdir()
    git(env, repo, "init", "-q", "--object-format=" + algorithm)
    if child:
        git(env, repo, "submodule", "add", "-q", child[1], "sub")
    for i in range(files):
        (repo / f"item{i}").write_bytes(str(i).encode())
    if unusual and os.name != "nt":
        (repo / "tab\tand\nnewline").write_bytes(b"file")
        (repo / "exec").write_bytes(b"run")
        (repo / "exec").chmod(0o755)
        (repo / "alias").symlink_to("exec")
    if native:
        (repo / "answer.c").write_bytes(b"int value(void) { return 1; }\n")
        (repo / (name + ".build")).write_bytes(b'c_sources = ["answer.c"];\n')
        body = "extern fn value() -> i32;"
    else:
        body = "fn value() -> i32 { return 1; }"
    (repo / (name + ".goose")).write_bytes(f"namespace {name};\n{body}\n".encode())
    git(env, repo, "add", ".")
    git(env, repo, "commit", "-qm", "package")
    return [name, repo.as_uri(), git(env, repo, "rev-parse", "HEAD")]


def project(work, deps):
    app = work / "app"
    app.mkdir()
    (app / "bit.project").write_text('format = 1; name = "app"; entry = "main.goose";\n'
                                     f'git = {json.dumps(deps)};\n')
    imports = "".join(f"import {name};\n" for name, _, _ in deps)
    total = " + ".join(f"{name}::value()" for name, _, _ in deps)
    (app / "main.goose").write_text(imports + f"fn main() {{ print({total}); }}\n")
    (app / "tests").mkdir()
    (app / "tests/check_test.goose").write_text(imports + f"fn main() {{ assert({total} == {len(deps)}); }}\n")
    snapshot = work / "snapshot"
    shutil.copytree(app, snapshot)
    return app, snapshot


def elapsed(start):
    return round((perf_counter_ns() - start) / 1e6, 3)


def space(root):
    # Logical bytes alone hide the cost of thousands of one-block files.
    # Count file allocation, excluding directory and filesystem metadata.
    if os.name == "nt":
        import ctypes
        import msvcrt
        info = ctypes.windll.kernel32.GetFileInformationByHandleEx
        info.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    logical = allocated = 0
    for path in root.rglob("*"):
        if path.is_dir():
            continue
        stat = path.lstat()
        logical += stat.st_size
        if os.name == "nt":
            # FILE_STANDARD_INFO starts with a LARGE_INTEGER AllocationSize.
            data = (ctypes.c_int64 * 3)()
            with path.open("rb") as file:
                if not info(msvcrt.get_osfhandle(file.fileno()), 1, data, ctypes.sizeof(data)):
                    raise ctypes.WinError()
            allocated += data[0]
        else:
            allocated += stat.st_blocks * 512
    return logical, allocated


def cpu():
    if os.name != "nt":
        import resource
        t = resource.getrusage(resource.RUSAGE_CHILDREN)
        return t.ru_utime + t.ru_stime


def measure(bit, work, case, rounds):
    env = isolated(work)
    if case == "nested":
        leaf = package(env, work, "leaf")
        deps = [package(env, work, "outer", child=package(env, work, "middle", child=leaf))]
    elif case == "native":
        deps = [package(env, work, "cdep", native=True)]
    elif case.startswith("large"):
        deps = [package(env, work, "large", files=4096)]
    else:
        deps = [package(env, work, f"dep{i}") for i in range(int(case.split("-")[1]))]
    cache = work / "cache"
    app, snap = project(work, deps)
    start = perf_counter_ns()
    run(env, app, bit, "lock", timeout=900)
    cold = elapsed(start)
    original = (app / "bit.lock").read_bytes()
    start = perf_counter_ns()
    hashes = prepare(bit, app, cache, snap / "bit.lock", env, native=("cdep",))
    export = elapsed(start)
    assert len(hashes) == len(deps)
    upgraded = (snap / "bit.lock").read_bytes()
    old, old_alloc = space(cache / "pkg/locked")
    new, new_alloc = space(cache / "pkg/snap-v1")
    result = dict(case=case, cold_lock_ms=cold, export_ms=export, git_bytes=old, snapshot_bytes=new,
                  git_allocated=old_alloc, snapshot_allocated=new_alloc, migration_allocated=old_alloc + new_alloc,
                  migration_bytes=old + new, lock_growth=len(upgraded) - len(original))
    flags = ("check", "--locked", "--offline")
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    run(dict(offline, PATH=str(work / "empty")), snap, bit, *flags)
    inputs = {"git": app, "snapshot": snap}
    for label, root in inputs.items():
        trace = work / (label + ".jsonl")
        # Keep identical environments for the two timed commands.
        run(dict(offline, GIT_TRACE2_EVENT=trace.as_posix()), root, bit, *flags)
        events = map(json.loads, trace.read_bytes().splitlines() if trace.exists() else [])
        calls = sum(e["event"] == "start" and "/" not in e["sid"] for e in events)
        assert (calls == 0) == (label == "snapshot"), (label, calls)
        result[label] = dict(git_calls=calls, ms=[])
        run(offline, root, bit, *flags)
    for i in range(rounds):
        for label in (inputs if i % 2 == 0 else reversed(inputs)):
            before = cpu()
            start = perf_counter_ns()
            run(offline, inputs[label], bit, *flags)
            result[label]["ms"].append(elapsed(start))
            if before is not None:
                result[label].setdefault("cpu_ms", []).append(round(1000 * (cpu() - before), 3))
    for label in inputs:
        result[label]["median_ms"] = median(result[label]["ms"])
    assert (app / "bit.lock").read_bytes() == original and (snap / "bit.lock").read_bytes() == upgraded
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=7)
    args = parser.parse_args()
    bit = args.exe.resolve()
    results = []
    for case in ("ordinary-1", "ordinary-8", "native", "nested", "large-4096", "ordinary-32"):
        work = Path(tempfile.mkdtemp(prefix="sb45-")).resolve()
        try:
            row = measure(bit, work, case, args.rounds)
            print(json.dumps(row), file=sys.stderr, flush=True)
            results.append(row)
        finally:
            discard(work)
    print(json.dumps(dict(platform=platform.platform(), git=git(isolated(bit.parent), bit.parent, "--version"),
                          binary=hashlib.sha256(bit.read_bytes()).hexdigest(), rows=results), indent=2))
