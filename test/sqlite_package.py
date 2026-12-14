"""Check pinned SQLite consumers, cold delivery, reviewed upgrades and lock rollback."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from packidx_cli import run
from release_target import standalone_environment
from sqlite_batch_cli import exercise

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from setup_sqlite_projects import APPS, CONTRACT, commit, environment, git, init, setup


LOCKED = ("--locked", "--offline")


def state(app):
    return tuple((app / name).read_bytes() for name in ("bit.project", "bit.lock"))


def check_clients(bit, work, root, oid):
    native, jit, homes = [], [], []
    for name in APPS:
        app = root / name
        original = state(app)
        package, = json.loads(original[1])["packages"]
        assert package["kind"] == "git" and package["commit"] == package["ref"] == oid
        assert package["url"] == (root / "sqlite").as_uri()
        env = environment(work / ("cold-" + name))
        offline = dict(env, GIT_ALLOW_PROTOCOL="")
        homes.append(offline)
        missing = run([bit, "check", *LOCKED], cwd=app, env=offline, code=1)
        assert b"run bit fetch" in missing.stderr, missing
        run([bit, "fetch", "--locked"], cwd=app, env=env)
        rejected = run([bit, "vendor", *LOCKED], cwd=app, env=offline, code=1)
        for hint in (b"native package sqlite.build", b"bit fetch --locked", b"bit build --locked --offline"):
            assert hint in rejected.stderr, rejected
        assert not (app / "vendor").exists()
        doc = run([bit, "doc", "--package", "sqlite", "with_memory", "--json"], cwd=app, env=offline)
        item, = json.loads(doc.stdout)["items"]
        example, = item["examples"]
        assert item["name"] == "sqlite::with_memory"
        assert example in (root / "sqlite/README.md").read_text(encoding="utf-8")
        # Follow the packaged README in a third project, without editing either app.
        if not native:
            notes = work / "notes"
            run([bit, "init", "notes"], cwd=work, env=offline)
            (notes / "main.goose").write_bytes(example.encode())
            run([bit, "add", "sqlite", "--git", package["url"], "--rev", oid], cwd=notes, env=env)
            result = run([bit, "run", *LOCKED], cwd=notes, env=offline)
            assert result.stdout.splitlines() == [b"ok"], result
            # Even SQLite's special names must be literal, missing read-only
            # files through the original API. Test only in this empty project.
            (notes / "main.goose").write_bytes(b'''import sqlite;
fn main() {
    let file = sqlite::with_database(":memory:", false) { sqlite::Status {} };
    let uri = sqlite::with_database("file::memory:", false) { sqlite::Status {} };
    assert(file.code == 14 && uri.code == 14);
}
''')
            run([bit, "run", *LOCKED], cwd=notes, env=offline)
        binary = work / (name + bit.suffix)
        run([bit, "build", *LOCKED, "-o", binary], cwd=app, env=offline)
        native.append([binary])
        jit.append([bit, "run", "--project", app / "bit.project", *LOCKED, "--"])
        assert state(app) == original
        assert not git(app, env, "status", "--porcelain")
    exercise(*native, standalone_environment(), work / "native")
    exercise(*jit, homes[0], work / "jit-data", get_env=homes[1])
    print("Two cold Git checkouts, package docs, native and JIT SQLite transactions passed", flush=True)


def check_upgrade(bit, work, root, first):
    lib = root / "sqlite"
    app, index = work / "trial", work / "index"
    env = environment(work / "trial-home")
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    init(index, env)
    (index / "registry.json").write_bytes(b'{"format":1}\n')
    records = index / "packages/sqlite"
    records.mkdir(parents=True)

    def publish(version, oid):
        record = dict(name="sqlite", version=version, url=lib.as_uri(), objectFormat="sha1", commit=oid)
        path = records / (version + ".json")
        path.write_bytes((json.dumps(record) + "\n").encode())
        commit(index, env, version, "registry.json", path.relative_to(index))

    def command(*args, code=0, settings=env):
        return run([bit, *args], cwd=app, env=settings, code=code)

    def preview(code=0):
        before = state(app)
        result = command("upgrade", "sqlite", code=code)
        assert state(app) == before, result
        assert b"check: passed" in result.stdout and b"build: passed" in result.stdout, result
        for backend in (b"jit", b"native"):
            assert b"test " + backend + (b": failed" if code else b": passed") in result.stdout, result
        return result

    publish("1.4.0", first)
    init(app, env)
    shutil.copyfile(root / APPS[0] / "main.goose", app / "main.goose")
    (app / "tests").mkdir()
    shutil.copyfile(root / APPS[0] / CONTRACT, app / CONTRACT)
    manifest, lock = app / "bit.project", app / "bit.lock"
    config = ('format = 3; name = "trial"; entry = "main.goose";\n'
              f'registries = [["team", "{index.as_uri()}"]];\n'
              'releases = [["sqlite", "team", "1.4.0"]];\n')
    manifest.write_bytes(config.encode())
    command("lock")
    original = lock.read_bytes()
    assert first.encode() in original
    source = lib / "sqlite.goose"
    source.write_bytes(source.read_bytes() + b"\nfn is_busy(s: Status) -> bool { return s.code == 5; }\n")
    good = commit(lib, env, "Add an optional status helper", "sqlite.goose")
    publish("1.4.1", good)
    exact = preview()
    assert exact.stdout.count(b'release "1.4.0"') == 2 and good.encode() not in exact.stdout, exact

    manifest.write_bytes(config.replace("1.4.0", "^1.4.0").encode())
    command("lock", "--offline", settings=offline)
    assert lock.read_bytes() == original
    old = commit(app, env, "Keep the original tested lock", "bit.project", "bit.lock", "main.goose", CONTRACT)
    candidate = preview()
    match = re.search(rb"^preview ([a-f0-9]+)\r?$", candidate.stdout, re.M)
    assert match and good.encode() in candidate.stdout, candidate
    command("upgrade", "sqlite", "--apply", match[1].decode())
    adopted = lock.read_bytes()
    assert good.encode() in adopted and first.encode() not in adopted
    command("doc", "--package", "sqlite", "is_busy", settings=offline)

    # A compatible signature and version range cannot detect a changed SQL type.
    call = b"sqlite3_bind_zeroblob(s.owner.handle, i, 0)"
    data = source.read_bytes()
    assert data.count(call) == 1
    source.write_bytes(data.replace(call, b"sqlite3_bind_null(s.owner.handle, i)"))
    bad = commit(lib, env, "Fixture only: change an empty BLOB to NULL", "sqlite.goose")
    publish("1.6.0", bad)
    command("lock")
    assert lock.read_bytes() == adopted
    broken = preview(code=1)
    assert bad.encode() in broken.stdout and b"--apply" not in broken.stdout, broken
    assert not re.search(rb"^preview ", broken.stdout, re.M), broken
    assert broken.stderr.splitlines().count(b"FAIL tests/empty_blob_test.goose (exit 1)") == 2, broken
    git(app, env, "restore", "--source", old, "--", "bit.lock")
    assert lock.read_bytes() == original
    command("test", "--native", *LOCKED, settings=offline)
    command("test", "--jit", *LOCKED, settings=offline)
    command("doc", "--package", "sqlite", "is_busy", settings=offline, code=1)
    assert lock.read_bytes() == original
    for name in APPS:
        client = root / name
        before = state(client)
        pinned = run([bit, "upgrade", "sqlite"], cwd=client, env=env)
        assert first.encode() in pinned.stdout and b"already locked: no changes" in pinned.stdout, pinned
        assert state(client) == before
    print("Fixed commits and exact version retained, 1.4.1 applied, 1.6.0 blocked, 1.4.0 restored", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    bit = parser.parse_args().exe.resolve(strict=True)
    with TemporaryDirectory(prefix="sb sqlite ") as tmp:
        work = Path(tmp).resolve()
        root = work / "projects"
        # Exercise failure after Git has already created read-only objects.
        try:
            setup(work / "missing-bit", root)
        except FileNotFoundError as exc:
            assert not root.exists(), exc
        else:
            raise AssertionError("setup unexpectedly succeeded without a compiler")
        if os.name == "posix":
            link = work / "reserved"
            link.symlink_to(root, target_is_directory=True)
            script = Path(__file__).resolve().parents[1] / "scripts/setup_sqlite_projects.py"
            result = run([sys.executable, script, "--exe", bit, "--out", link],
                         cwd=work, env=environment(work / "reserved-home"), code=1)
            assert link.is_symlink() and not root.exists() and b"FileExistsError" in result.stderr, result
        oid = setup(bit, root)
        try:
            setup(bit, root)
        except FileExistsError:
            pass
        else:
            raise AssertionError("setup accepted an existing output directory")
        lib = root / "sqlite"
        before = state(lib)
        env = dict(environment(work / "library"), GIT_ALLOW_PROTOCOL="")
        for mode in ("--jit", "--native"):
            result = run([bit, "test", mode, *LOCKED], cwd=lib, env=env)
            assert b"2 passed, 0 failed" in result.stdout, result
        assert state(lib) == before
        assert not git(lib, env, "status", "--porcelain")
        check_clients(bit, work, root, oid)
        check_upgrade(bit, work, root, oid)


if __name__ == "__main__":
    main()
