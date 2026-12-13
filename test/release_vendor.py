"""Send locked projects between release runners, separately from the eight assets."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tarfile
import tempfile

from project_vendor_format import discard, exercise, inventory, locked_sources, verify
from project_vendor_delivery import damage_checks, git_starts
from project_snapshot import hide_git, isolated, run
from release_target import check_release_target


HERE = Path(__file__).resolve().parent
HANDOFF = "vendor-handoff.tar"
PROJECTS = ("format1", "format3")
INPUTS = ("bit.project", "bit.lock", "main.goose", "tests", "vendor")


def produce(bit, archive):
    # This runner has the unpacked candidate. The receivers get only the
    # project inputs, original lock and actual bit vendor output.
    work = Path(tempfile.mkdtemp(prefix="sb-send-")).resolve()
    try:
        exercise(bit, work)
        with tarfile.open(archive, "x") as tar:
            for project in PROJECTS:
                for name in INPUTS:
                    tar.add(work / project / name, arcname=f"{project}/{name}")
    finally:
        discard(work)


def unpack(archive, digest, destination):
    with archive.open("rb") as src:
        # Ubuntu 22.04 also runs this smoke test with Python 3.10.
        sha = hashlib.sha256()
        for chunk in iter(lambda: src.read(128 * 1024), b""):
            sha.update(chunk)
        if sha.hexdigest() != digest:
            raise ValueError("vendor handoff differs from the producing job")
        src.seek(0)
        with tarfile.open(fileobj=src, mode="r:") as tar:
            seen = set()
            locks = {f"{project}/bit.lock" for project in PROJECTS}
            for member in tar:
                parts = member.name.split("/")
                key = member.name.casefold()
                if (len(parts) < 2 or parts[0] not in PROJECTS or parts[1] not in INPUTS
                        or any(p in ("", ".", "..") for p in parts)
                        or "\\" in member.name or ":" in member.name or key in seen
                        or not (member.isdir() or member.isfile())):
                    raise ValueError(f"unexpected handoff member: {member.name}")
                if parts[1] not in ("tests", "vendor") and (len(parts) != 2 or not member.isfile()):
                    raise ValueError(f"unexpected handoff member: {member.name}")
                seen.add(key)
                locks.discard(member.name)
            if locks:
                raise ValueError("missing handoff lock")
            tar.extractall(destination, filter="data")


def receive(bit, archive, digest, work, target):
    # Empty cache and no Git even for deps and test workers. The producer's
    # repository URLs are deliberately unusable on the receiving runner.
    root = work / "跨机 delivery"
    unpack(archive, digest, root)
    for project in PROJECTS:
        app = root / project
        cold = work / ("cold-" + project)
        cold.mkdir()
        env = hide_git(isolated(cold), cold)
        lock, nodes = locked_sources(bit, app / "bit.project", env)
        if json.loads(lock)["format"] != int(project[-1]):
            raise ValueError(f"wrong original lock for {project}")
        if project == "format3":
            packages = {node["name"]: node for node in nodes}
            if (packages["extra"]["version"] != "1.4.0"
                    or packages["extra"]["scopes"] != {"application": "direct", "tests": "transitive"}
                    or packages["helper"]["scopes"] != {"tests": "direct"}):
                raise ValueError("the selected version or test scope changed during transfer")
        verify(app / "vendor", lock, nodes)
        before = inventory(app, lock)
        run(env, app, bit, "check", "--vendored")
        program = cold / ("program" + bit.suffix)
        run(env, app, bit, "build", "--vendored", "-o", program)
        check_release_target(program, target)
        for command in ([bit, "run", "--vendored"], [program]):
            if run(env, app, *command).splitlines() != [b"1"]:
                raise ValueError(f"unexpected result from {command}")
        for backend in ("--jit", "--native"):
            report = run(env, app, bit, "test", "--vendored", backend)
            if report.splitlines() != [b"ok tests/value_test.goose", b"1 passed, 0 failed"]:
                raise ValueError(f"unexpected {project} {backend} results: {report!r}")
        damage_checks(bit, env, app, nested=project == "format1")
        if inventory(app, lock) != before or git_starts(cold / "trace") or (cold / "cache/pkg").exists():
            raise ValueError(f"{project}: inputs changed or Git/cache used")
        print(f"Transferred {project} to {target}: {hashlib.sha256(lock).hexdigest()}, "
              "native/JIT output 1, tests passed, recovery passed, zero Git starts", flush=True)


def check_dependencies(bit, previous, assets, digest, work, target, env, invoke):
    work.mkdir()
    receive(bit, assets / HANDOFF, digest, work, target)
    for name, options in (
        ("cache_dir", ["--previous", previous] if previous else []),
        ("project_edit", []),
        ("project_upgrade", []),
        ("project_vendored", ["--delivery"] + (["--previous-exe", previous] if previous else [])),
    ):
        print(f"Checking {name} with unpacked {target} toolchain", flush=True)
        result = invoke([sys.executable, HERE / f"{name}.py", "--exe", bit, *options],
                        work, env, timeout=900)
        print(result.stdout.decode(errors="replace").strip(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    produce(args.exe.resolve(), args.out / HANDOFF)
