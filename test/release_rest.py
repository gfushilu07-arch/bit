"""Check installed REST applications and read-only and writable database rollbacks."""
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys

from logstored_service import serving
from projtest_cli import check_report_json
from release_project import release_language
from release_target import check_release_target, standalone_environment

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ["--locked", "--offline"]
LEGACY = ("logstore", "logstored", "http1", "http1server", "url", "blobput/sqlite")


def runtime_id(root):
    """Independently recompute src/main.cpp RuntimeVersion from the build checkout."""
    header = (root / "src/runtime_inline.h").read_bytes()
    names = re.findall(rb'\{ "([a-z0-9_]+\.h)", string_view\(', header)
    source = b"".join((root / "src/runtime" / name.decode("ascii")).read_bytes() for name in names)
    if not names or source != b"".join(re.findall(rb'R"GSRT\((.*?)\)GSRT"', header, re.S)):
        raise ValueError("generated runtime differs from the checked-out runtime")
    value = 14695981039346656037
    for byte in source:
        value = ((value ^ byte) * 1099511628211) & 0xffffffffffffffff
    return f"{value >> 16:012x}"


def identities(version, identity, compatibility, root=ROOT):
    abi = runtime_id(root)
    expected = f"{release_language(version)} {version} (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build {version}, runtime {abi})"
    if identity != expected or compatibility != f"goose {version} (runtime {abi})":
        raise ValueError(f"compiler or runtime mismatch: expected {expected}, got {identity} / {compatibility}")


def copy_inputs(examples, dest, names):
    for name in names:
        path = examples / name
        if not (path / "bit.lock").is_file():
            raise ValueError(f"missing {name}/bit.lock in {examples}")
        shutil.copytree(path, dest / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    return {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()}


def unchanged(files):
    for path, data in files.items():
        if path.read_bytes() != data:
            raise ValueError(f"changed original project input: {path}")


def build(tool, project, work, env, target, run):
    output = work / (project.name + tool.suffix)
    run([tool, "check", *FLAGS], project, env)
    run([tool, "build", "-O2", *FLAGS, "-o", output], project, env)
    check_release_target(output, target)
    return output


def isolated(env, work):
    cache = str(work / "home")
    return dict(env, SUNBIT_HOME=cache, GOOSE_HOME=cache, SUNBIT_CACHE_DIR=str(work / "cache"), GIT_ALLOW_PROTOCOL="")


def original_service(bit, previous, work, env, target, run):
    """Use the original app sources, a single frozen DB and a clean copy per compiler."""
    projects = work / "original"
    files = copy_inputs(previous.parent / "examples", projects, LEGACY)
    native = standalone_environment()
    db = work / "seed.sqlite"
    for stage, tool in (("baseline", previous), ("upgrade", bit), ("rollback", previous)):
        dest = work / stage
        dest.mkdir()
        settings = isolated(env, dest)
        cli = build(tool, projects / "logstore", dest, settings, target, run)
        service = build(tool, projects / "logstored", dest, settings, target, run)
        if stage == "baseline":
            data = dest / "events.jsonl"
            data.write_bytes(b'{"level":"error"}\n{"level":"warn"}\n{"level":"error"}\n')
            imported = run([cli, "import", db, data], dest, native)
            if imported.stdout.splitlines() != [b"3"] or imported.stderr:
                raise ValueError(f"creating baseline database: {imported}")
            frozen = db.read_bytes()
        replica = dest / "copy.sqlite"
        shutil.copyfile(db, replica)
        count = run([cli, "count", replica, "--level", "error"], dest, native)
        if count.stdout.splitlines() != [b"2"] or count.stderr:
            raise ValueError(f"{stage}: wrong CLI count: {count}")
        with serving([service], dest, native, replica, 2) as app:
            app.request("/health")
            app.request("/count?level=error", 200, b"2\n")
            app.finish(1)
        with closing(sqlite3.connect(replica.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            if con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError(f"{stage}: database integrity failure")
        if replica.read_bytes() != frozen or db.read_bytes() != frozen:
            raise ValueError(f"{stage}: database contents changed")
        unchanged(files)
        print(f"{stage}: original logstore and logstored count 2, unchanged locks and database", flush=True)


def writable_service(bit, previous, work, env, target, run):
    """Change only the compiler. Keep the original locked sources and one writable database."""
    from user_contract import Case, PROJECTS, encode, replay
    from user_service import service

    projects = work / "original"
    files = copy_inputs(previous.parent / "examples", projects, PROJECTS)
    db = work / "users.sqlite"
    native = standalone_environment()
    before = (23, "before", 1)
    after = (23, "after", 2)
    first = encode(dict(id=23, name="before", version=1))
    second = encode(dict(id=23, name="after", version=2))
    create = Case("POST", "/users", encode(dict(id=23, name="before")), 201, "Created", first, before)
    read = Case("GET", "/users/23", b"", 200, "Ok", first, before)
    update = Case("PUT", "/users/23", encode(dict(name="after", version=1)), 200, "Ok", second, after)
    stale = Case("PUT", "/users/23", encode(dict(name="stale", version=1)), 409, "Conflict",
                 b'{"error":"version_conflict"}', after)
    verify = Case("GET", "/users/23", b"", 200, "Ok", second, after)
    for stage, tool, requests in (("baseline", previous, [create]), ("upgrade", bit, [read, update, stale]),
                                  ("rollback", previous, [verify])):
        dest = work / stage
        dest.mkdir()
        server = build(tool, projects / "userd", dest, isolated(env, dest), target, run)
        with service([server], db, native, len(requests)) as (_, port):
            replay(port, db, requests)
        # Reopen after STOP. A missing file must not be silently recreated.
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=0)) as con:
            con.execute("BEGIN EXCLUSIVE")
            rows = con.execute("SELECT id,name,version FROM users ORDER BY id").fetchall()
            if rows != [requests[-1].row] or con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError(f"{stage}: invalid userd database after shutdown: {rows}")
        unchanged(files)
        print(f"{stage}: original userd, HTTP {[c.status for c in requests]}, persisted {rows}", flush=True)


def check_rest_rollback(bit, previous, work, env, target, run, *, previous_version):
    original_service(bit, previous, work, env, target, run)
    # previous_package verifies the pinned archive before this point. D07
    # predates userd. A missing source in any newer archive is an error.
    if previous_version != "snapshot-bf7427e":
        writable_service(bit, previous, work / "writable", env, target, run)


def check_workpool(bit, project, env, run, *, workpool_copy):
    required = {"tests/pool_test.goose"}
    if workpool_copy:
        required.update(("tests/owned_test.goose", "tests/restart_test.goose"))
    tests = sorted(p.relative_to(project).as_posix() for p in (project / "tests").glob("*_test.goose"))
    if missing := required.difference(tests):
        raise ValueError(f"missing packaged workpool tests: {sorted(missing)}")
    expected = dict(format=1, mode="run", passed=len(tests), failed=0,
                    tests=[dict(path=path, status="passed", exit_code=0) for path in tests])
    for backend in ("--jit", "--native"):
        result = run([bit, "test", *FLAGS, backend, "--json"], project, env)
        check_report_json(result.stdout, expected)
        print(f"workpool {backend}: {', '.join(tests)} passed", flush=True)


def check_rest(bit, previous, work, env, target, version, identity, run, *, workpool_copy=True,
               previous_version=None):
    if not __debug__:
        raise RuntimeError("REST checks require Python assertions")
    if previous and not (previous.parent / "examples/logstored/bit.lock").is_file():
        raise ValueError("REST rollback requires the original logstored project from SUNB-95 or later")
    work.mkdir()
    env = isolated(env, work)
    env.pop("PYTHONOPTIMIZE", None)
    goose = bit.with_name("goose" + bit.suffix)
    check_release_target(goose, target)
    compatibility = run([goose, "version"], work, env)
    identities(version, identity, compatibility.stdout.decode().strip())
    for symbol in ("notify_progress", "wait_progress"):
        result = run([bit, "doc", "--std", "io", symbol, "--json"], work, env)
        if not any(item["name"] == f"io::{symbol}" for item in json.loads(result.stdout)["items"]):
            raise ValueError(f"missing installed io::{symbol}")

    source = work / "rest"
    files = copy_inputs(bit.parent / "examples", source, (
        "userd", "userctl", "userapi", "userstore", "workpool", "httpclient",
        "http1server", "httproute", "http1", "url", "blobput/sqlite"))
    check_workpool(bit, source / "workpool", env, run, workpool_copy=workpool_copy)
    server = build(bit, source / "userd", work, env, target, run)
    client = build(bit, source / "userctl", work, env, target, run)
    from user_client import concurrent
    from user_service import service
    native = standalone_environment()
    concurrent(([server], native), ([client], native), work)
    with service([server], work / "probe.db", native, 1) as (_, port):
        ready = run([client, str(port), "ready"], work, native)
        if ready.stdout.splitlines() != [b'200 {"ok":true}'] or ready.stderr:
            raise ValueError(f"failed userctl readiness: {ready}")
    unchanged(files)
    print("Original REST locks, native creation, conflict, overload, readiness and restart passed", flush=True)

    drill = bit.parent / "test/user_packages.py"
    result = run([sys.executable, "-I", "-B", "-u", drill, "--exe", bit, "--target", target], work, env, timeout=600)
    print(result.stdout.decode().strip(), flush=True)
    if previous:
        check_rest_rollback(bit, previous, work, env, target, run, previous_version=previous_version)
