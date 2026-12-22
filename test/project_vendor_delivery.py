"""Delivery and recovery checks using the real locks from project_vendor_format."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
from time import perf_counter_ns

from project_vendor_format import inventory
from project_snapshot import elapsed, hide_git, isolated, run, space


def git_starts(trace):
    if not trace.exists():
        return 0
    events = map(json.loads, trace.read_bytes().splitlines())
    return sum(e["event"] == "start" and "/" not in e["sid"] for e in events)


def damage_checks(bit, env, app, nested):
    """Break only a disposable copy. Restore and recheck it after every failure."""
    vendor = app / "vendor"
    name = "leaf.goose" if nested else "extra.goose"
    target, = (vendor / "src").rglob(name)
    raw = target.read_bytes()
    stamp = target.stat()
    lock = (app / "bit.lock").read_bytes()
    original = inventory(vendor, lock)

    def check(reason=None):
        run(env, app, bit, "check", "--vendored", error=reason)

    target.unlink()
    check(b"expected regular file")
    target.write_bytes(raw)
    check()
    extra = vendor / "src" / "unknown"
    extra.write_bytes(b"unexpected")
    check(b"unexpected vendor entry")
    extra.unlink()
    check()
    changed = raw.replace(b"return 1", b"return 9")
    assert changed != raw and len(changed) == len(raw)
    target.write_bytes(changed)
    os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert target.stat().st_mtime_ns == stamp.st_mtime_ns
    check(b"blob does not match")
    target.write_bytes(raw)
    check()

    if os.name != "nt":
        target.chmod(0o744)
        check(b"execute bits differ")
        target.chmod(0o644)
        check()
        target.unlink()
        target.symlink_to(app / "main.goose")
        check(b"expected regular file")
        target.unlink()
        target.write_bytes(raw)
    else:
        # Junctions require no developer-mode symlink privilege. Use only
        # fixed relative names under this private test directory.
        objects = vendor / "objects"
        backup = app / "proofs"
        objects.rename(backup)
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", "objects", r"..\proofs"],
                       cwd=vendor, check=True, capture_output=True, timeout=15)
        try:
            check(b"unsupported reparse point")
        finally:
            objects.rmdir()
            backup.rename(objects)
    check()
    assert inventory(vendor, lock) == original


def transfer(bit, env, source, destination, restore, record):
    name = "离线 工程 " + source.name
    app = destination / name
    start = perf_counter_ns()
    shutil.copytree(source, app)
    record["copy_ms"] = elapsed(start)
    if restore:
        # Some WSL Windows mounts expose all files as executable. Prove
        # that the lossy copy fails, then transport the same tree in a tar.
        assert any(p.stat().st_mode & 0o111 for p in (app / "vendor/src").rglob("*.goose"))
        run(env, app, bit, "check", "--vendored", error=b"execute bits differ")
        archive = destination / (name + ".tar")
        start = perf_counter_ns()
        with tarfile.open(archive, "x") as tar:
            tar.add(source, arcname=name)
        with tarfile.open(archive) as tar:
            tar.extractall(restore, filter="data")
        record.update(archive_bytes=archive.stat().st_size, restore_ms=elapsed(start))
        app = restore / name
    return app


def delivery(bit, work, other_volume=None, restore_to=None, previous=None):
    """A directory-only CI run and an explicitly enforced cross-volume run."""
    if other_volume and other_volume.stat().st_dev == work.stat().st_dev:
        raise ValueError("--other-volume must be on a different volume from the producer")
    if restore_to and (os.name == "nt" or not other_volume or
                       restore_to.stat().st_dev == other_volume.stat().st_dev):
        raise ValueError("--restore-to needs a separate POSIX volume and a lossy --other-volume")
    reports = json.loads((work / "report.json").read_bytes())
    assert not (work / "repos").exists() and not (work / "cache").exists()
    cache = work / "retired-cache"
    # The older candidate resolves its ordinary package cache under SUNBIT_HOME.
    warm = dict(isolated(work), SUNBIT_HOME=str(cache), SUNBIT_CACHE_DIR=str(cache), GIT_ALLOW_PROTOCOL="")
    summary = dict(system=platform.system(), machine=platform.machine(),
                   compiler=run(warm, work, bit, "version").decode().strip(), cases={})
    if previous:
        summary["previous"] = run(warm, work, previous, "version").decode().strip()
        if summary["previous"] == summary["compiler"] or not summary["previous"].startswith(("bit lang ", "Sunbit ")):
            raise ValueError("--previous-exe must be a different bit lang toolchain")

    with ExitStack() as stack:
        def scratch(parent):
            return Path(stack.enter_context(tempfile.TemporaryDirectory(dir=parent, prefix="sb54-"))).resolve()

        destination = scratch(other_volume or work)
        restore = scratch(restore_to) if restore_to else None
        summary["devices"] = [p.stat().st_dev for p in (work, destination, restore) if p]
        for version, report in reports.items():
            source = work / ("format" + version)
            lock = (source / "bit.lock").read_bytes()
            assert hashlib.sha256(lock).hexdigest() == report["lock_sha256"]
            original = inventory(source, lock)
            record = summary["cases"][version] = dict(lock_sha256=report["lock_sha256"])
            expected = report["output"].encode()

            def run_locked(compiler):
                output = run(warm, source, compiler, "run", "--locked", "--offline")
                assert output.strip() == expected, (compiler, output)
                assert (source / "bit.lock").read_bytes() == lock, compiler

            if previous:
                run_locked(previous)
                assert inventory(source, lock) == original
            start = perf_counter_ns()
            run_locked(bit)
            record["cached_run_ms"] = elapsed(start)

            # Formats 2 and 3 are two generations of the registry project.
            # Transfer the latest and the independent Git/submodule project.
            if version in ("1", "3"):
                cold = scratch(work)
                env = hide_git(isolated(cold), cold)
                # A positive control distinguishes a zero count from a broken
                # trace configuration. Measure process starts outside the timers.
                trace = cold / "ordinary.jsonl"
                traced = dict(warm, GIT_TRACE2_EVENT=trace.as_posix())
                run(traced, source, bit, "check", "--locked", "--offline")
                record["cached_git_calls"] = git_starts(trace)
                assert record["cached_git_calls"] > 0
                app = transfer(bit, env, source, destination, restore, record)
                assert inventory(app, lock) == original
                record["vendor_bytes"], record["allocated_bytes"] = space(app / "vendor")
                start = perf_counter_ns()
                run(env, app, bit, "check", "--vendored")
                record["check_ms"] = elapsed(start)
                start = perf_counter_ns()
                assert run(env, app, bit, "run", "--vendored").strip() == expected
                record["run_ms"] = elapsed(start)
                program = cold / ("program.exe" if os.name == "nt" else "program")
                run(env, app, bit, "build", "--vendored", "-o", program)
                assert run(env, app, program).strip() == expected
                for backend in ("jit", "native"):
                    lines = run(env, app, bit, "test", "--vendored", "--" + backend).decode().splitlines()
                    assert lines[-1] == report["tests"][backend], lines
                damage_checks(bit, env, app, nested=version == "1")
                if version == "3":
                    run(env, work / "changed", bit, "check", "--vendored", error=b"commit does not match")
                assert inventory(app, lock) == original
                record["git_calls"] = git_starts(cold / "trace")
                assert record["git_calls"] == 0 and not (cold / "cache/pkg").exists()

            # Reopen the untouched producer after the consumer failures.
            run(warm, source, bit, "vendor", "--locked", "--offline")
            run(warm, source, bit, "check", "--vendored")
            assert inventory(source, lock) == original
            if previous:
                run_locked(previous)
                result = run(warm, source, previous, "test", "--jit", "--locked", "--offline")
                assert result.decode().splitlines()[-1] == report["tests"]["jit"]
                assert inventory(source, lock) == original
                record["rollback"] = True
            print("Delivery format", version, json.dumps(record, sort_keys=True), flush=True)
    print("Delivery report", json.dumps(summary, sort_keys=True), flush=True)
