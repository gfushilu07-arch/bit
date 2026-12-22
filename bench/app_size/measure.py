"""Paired offline delivery measurements for the three pinned edit/build programs."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns

from probe import EXE, WINDOWS, MAC, build_args, commands, environment, flags, workloads
from exercise import exercise
from report import schedule, validate
from inspect_binary import inspect_file

ROOT = Path(__file__).resolve().parents[2]
TARGET = "windows-x64" if WINDOWS else ("macos-" + ("arm64" if platform.machine() == "arm64" else "x64")
                                        if MAC else "linux-x64")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_flags(trace, mode):
    runtime, link = commands(trace)
    cflags, ldflags = flags(size=mode == "small" and not MAC, gc=mode == "small")
    tracked = ("-O", "-ffunction-sections", "-fdata-sections", "-fno-function-sections",
               "-fno-data-sections", "-Wl,--gc", "-Wl,--no-gc", "-Wl,-dead_strip",
               "/O", "/Gy", "/Gw", "/link")
    for args in (runtime, link):
        for arg in args[1:]:
            # The fixed applications never need to pass raw linker options
            # beyond the selected profile and the Darwin stack reservation.
            if (arg in ("-s", "-x", "-S", "-Xlinker") or arg.startswith("-Wl,") and
                    arg not in (*ldflags, "-Wl,-stack_size,0x4000000")):
                raise ValueError(f"unexpected linker option: {arg}")
    actual = [[f for f in args[1:] if f.startswith(tracked)] for args in (runtime, link)]
    if actual != [cflags, cflags + ldflags]:
        raise ValueError(f"unexpected optimization flags: {actual}")
    return actual


def stage(source, directory):
    # The SDK is a temporary copy. Remove the whole tree before the first launch.
    directory.mkdir()
    bit = directory / source.name
    shutil.copy2(source, bit)
    tcclib = source.parent / "tcclib"
    if not tcclib.is_dir() and source.parent.name in ("Release", "Debug", "RelWithDebInfo"):
        tcclib = source.parent.parent / "tcclib"  # multi-configuration CMake tree
    shutil.copytree(tcclib, directory / "tcclib")
    shutil.copytree(ROOT / "stdlib", directory / "stdlib")
    return bit


def build(source, work, files, mode, destination):
    bit = stage(source, work / "sdk")
    home = work / "cache"
    project = work / "app"
    project.mkdir()
    for path, contents in files.items():
        (project / path).write_bytes(contents.encode())
    exe = project / ("program" + EXE)
    options = [] if mode == "default" else ["--profile", mode]
    env = environment(home)
    start = monotonic_ns()
    result = subprocess.run([bit, *build_args(), *options, "-o", exe], cwd=project, env=env, timeout=120,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    elapsed = monotonic_ns() - start
    if result.returncode or any((project / p).read_bytes() != text.encode() for p, text in files.items()):
        raise ValueError(f"failed build or changed input: {result.stdout}")
    actual = verify_flags(result.stdout, mode)
    generated, = home.glob("build/prog/*/**/generated/main.c")
    obj, = home.glob("build/runtime/*/*/goose_runtime." + ("obj" if WINDOWS else "o"))
    sidecars = [p for p in work.rglob("*") if p.suffix.lower() in (".pdb", ".dsym", ".debug")]
    if sidecars:
        raise ValueError(f"unexpected separate symbols: {sidecars}")
    shutil.copy2(exe, destination)
    if digest(destination) != digest(exe):
        raise ValueError("deployment changed binary")
    return dict(build_ns=elapsed, generated_c=generated.stat().st_size, runtime_object=obj.stat().st_size,
                flags=actual, separate_symbols=0)


def measure(bit, files, app, mode, pair):
    with TemporaryDirectory() as delivery:
        exe = Path(delivery).resolve() / ("program" + EXE)
        with TemporaryDirectory() as tmp:
            row = build(bit, Path(tmp).resolve(), files, mode, exe)
        variants = {}
        for name in ("original", "stripped"):
            if name == "stripped":
                if WINDOWS:
                    # MSVC release produced neither a COFF table nor a PDB.
                    # There is no strip operation or second timing to invent.
                    if variants["original"]["symbols"] or variants["original"]["debug"]:
                        raise ValueError("unexpected MSVC symbols")
                    break
                subprocess.run(["/usr/bin/strip", "-x" if MAC else "-s", exe], timeout=30, check=True)
                if TARGET == "macos-arm64":
                    subprocess.run(["/usr/bin/codesign", "--verify", exe], timeout=30, check=True)
            info = inspect_file(exe, TARGET)
            if info["external"] or info["debug"]:
                raise ValueError("unexpected dependency or debug information")
            if name == "stripped" and any(info[k] != variants["original"][k]
                                          for k in ("entry", "imports", "exports")):
                raise ValueError("strip changed entry, dependencies or exports")
            size = exe.stat().st_size
            info.update(bytes=size, total=size + sum(info["external"].values()), sha256=digest(exe))
            info["first"] = exercise(exe, app)
            info["repeat"] = exercise(exe, app)
            if info["sha256"] != digest(exe):
                raise ValueError("executable changed")
            variants[name] = info
        return dict(app=app, mode=mode, pair=pair, **row, variants=variants)


def run(args):
    if args.rounds < 1:
        raise ValueError("expected a positive number of rounds")
    inputs = workloads.read_inputs(args.examples)
    bit = args.exe.resolve()
    rows = []
    identity = digest(bit)
    with TemporaryDirectory() as home:
        tools = subprocess.check_output([bit, "toolchain", "--cc", build_args()[2], "--json"],
                                        env=environment(home), timeout=60)
        cc = json.loads(tools)["cc"]
    host = dict(os=platform.mac_ver()[0] if MAC else platform.release(), compiler=cc["name"],
                version=cc["version"])
    for app, mode, pair in schedule(args.rounds):
        row = measure(bit, inputs[app], app, mode, pair)
        print(app, mode, pair, row["variants"]["original"]["total"], flush=True, file=sys.stderr)
        rows.append(row)
    if digest(bit) != identity:
        raise ValueError("compiler changed")
    data = dict(format=1, target=TARGET, host=host, bit=identity, fixtures=workloads.BASE,
                revision=workloads.REV, rounds=args.rounds, samples=rows)
    validate(data)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--examples", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=4)
    run(parser.parse_args())
