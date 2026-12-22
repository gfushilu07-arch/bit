"""Check pinned SQLite consumers, cold delivery, reviewed upgrades and lock rollback."""
import argparse
import importlib.util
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

LOCKED = ("--locked", "--offline")


def state(app):
    return tuple((app / name).read_bytes() for name in ("bit.project", "bit.lock"))


def check_clients(bit, work, root, oid, installer):
    native, jit, homes = [], [], []
    for name in installer.APPS:
        app = root / name
        original = state(app)
        package, = json.loads(original[1])["packages"]
        assert package["kind"] == "git" and package["commit"] == package["ref"] == oid
        assert package["url"] == (root / "sqlite").as_uri()
        env = installer.environment(work / ("cold-" + name))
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
        assert not installer.git(app, env, "status", "--porcelain")
    exercise(*native, standalone_environment(), work / "native")
    exercise(*jit, homes[0], work / "jit-data", get_env=homes[1])
    print("Two cold Git checkouts, package docs, native and JIT SQLite transactions passed", flush=True)


def check_upgrade(bit, work, root, first, installer, previous):
    lib = root / "sqlite"
    app, index = work / "trial", work / "index"
    env = installer.environment(work / "trial-home")
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    installer.init(index, env)
    (index / "registry.json").write_bytes(b'{"format":1}\n')
    records = index / "packages/sqlite"
    records.mkdir(parents=True)

    def publish(version, oid):
        record = dict(name="sqlite", version=version, url=lib.as_uri(), objectFormat="sha1", commit=oid)
        path = records / (version + ".json")
        path.write_bytes((json.dumps(record) + "\n").encode())
        installer.commit(index, env, version, "registry.json", path.relative_to(index))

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
    installer.init(app, env)
    shutil.copyfile(root / installer.APPS[0] / "main.goose", app / "main.goose")
    (app / "tests").mkdir()
    shutil.copyfile(root / installer.APPS[0] / installer.CONTRACT, app / installer.CONTRACT)
    manifest, lock = app / "bit.project", app / "bit.lock"
    config = ('format = 3; name = "trial"; entry = "main.goose";\n'
              f'registries = [["team", "{index.as_uri()}"]];\n'
              'releases = [["sqlite", "team", "1.4.0"]];\n')
    manifest.write_bytes(config.encode())
    run([previous or bit, "lock"], cwd=app, env=env)
    original = lock.read_bytes()
    assert first.encode() in original

    def test_previous():
        for mode in ("--jit", "--native"):
            result = run([previous, "test", mode, *LOCKED], cwd=app, env=offline)
            assert b"1 passed, 0 failed" in result.stdout, result
            assert lock.read_bytes() == original

    if previous:
        test_previous()
    source = lib / "sqlite.goose"
    source.write_bytes(source.read_bytes() + b"\nfn is_busy(s: Status) -> bool { return s.code == 5; }\n")
    good = installer.commit(lib, env, "Add an optional status helper", "sqlite.goose")
    publish("1.4.1", good)
    exact = preview()
    assert exact.stdout.count(b'release "1.4.0"') == 2 and good.encode() not in exact.stdout, exact

    manifest.write_bytes(config.replace("1.4.0", "^1.4.0").encode())
    command("lock", "--offline", settings=offline)
    assert lock.read_bytes() == original
    old = installer.commit(app, env, "Keep the original tested lock",
                           "bit.project", "bit.lock", "main.goose", installer.CONTRACT)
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
    bad = installer.commit(lib, env, "Fixture only: change an empty BLOB to NULL", "sqlite.goose")
    publish("1.6.0", bad)
    command("lock")
    assert lock.read_bytes() == adopted
    broken = preview(code=1)
    assert bad.encode() in broken.stdout and b"--apply" not in broken.stdout, broken
    assert not re.search(rb"^preview ", broken.stdout, re.M), broken
    assert broken.stderr.splitlines().count(b"FAIL tests/empty_blob_test.goose (exit 1)") == 2, broken
    installer.git(app, env, "restore", "--source", old, "--", "bit.lock")
    assert lock.read_bytes() == original
    command("test", "--native", *LOCKED, settings=offline)
    command("test", "--jit", *LOCKED, settings=offline)
    command("doc", "--package", "sqlite", "is_busy", settings=offline, code=1)
    assert lock.read_bytes() == original
    if previous:
        test_previous()
        print("Previous compiler created and recovered the SQLite lock on JIT and native", flush=True)
    for name in installer.APPS:
        client = root / name
        before = state(client)
        pinned = run([bit, "upgrade", "sqlite"], cwd=client, env=env)
        assert first.encode() in pinned.stdout and b"already locked: no changes" in pinned.stdout, pinned
        assert state(client) == before
    print("Fixed commits and exact version retained, 1.4.1 applied, 1.6.0 blocked, 1.4.0 restored", flush=True)


def main():
    if not __debug__:
        raise RuntimeError("SQLite package checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--previous-exe", type=Path, help="author and retest the original lock with this compiler")
    parser.add_argument("--unpacked", action="store_true", help="use the installer and examples shipped with bit")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    package = bit.parent if args.unpacked else Path(__file__).resolve().parents[1]
    script = (package / "scripts/setup_sqlite_projects.py").resolve(strict=True)
    # Resolve the exact installer. An absent packaged file must never
    # silently import the source checkout's installer or its examples.
    spec = importlib.util.spec_from_file_location("setup_sqlite_projects", script)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    previous = args.previous_exe.resolve(strict=True) if args.previous_exe else None
    with TemporaryDirectory(prefix="sb sqlite ") as tmp:
        work = Path(tmp).resolve()
        if previous:
            def version(tool):
                result = run([tool, "version"], cwd=work, env=installer.environment(work / "identity"))
                match = re.match(rb"(?:bit lang|Sunbit) (\S+) \(", result.stdout)
                if not match or result.stderr:
                    raise ValueError(f"unexpected compiler identity: {result}")
                return match[1]

            if version(bit) == version(previous):
                parser.error("--previous-exe requires a different toolchain version")
        root = work / "projects"
        # Exercise failure after Git has already created read-only objects.
        try:
            installer.setup(work / "missing-bit", root)
        except FileNotFoundError as exc:
            assert not root.exists(), exc
        else:
            raise AssertionError("setup unexpectedly succeeded without a compiler")
        if os.name == "posix":
            link = work / "reserved"
            link.symlink_to(root, target_is_directory=True)
            result = run([sys.executable, script, "--exe", bit, "--out", link],
                         cwd=work, env=installer.environment(work / "reserved-home"), code=1)
            assert link.is_symlink() and not root.exists() and b"FileExistsError" in result.stderr, result
        oid = installer.setup(bit, root)
        try:
            installer.setup(bit, root)
        except FileExistsError:
            pass
        else:
            raise AssertionError("setup accepted an existing output directory")
        lib = root / "sqlite"
        before = state(lib)
        expected = sum(path.endswith("_test.goose") for path in installer.LIB_FILES)
        assert expected >= 2
        env = dict(installer.environment(work / "library"), GIT_ALLOW_PROTOCOL="")
        for mode in ("--jit", "--native"):
            result = run([bit, "test", mode, *LOCKED], cwd=lib, env=env)
            assert f"{expected} passed, 0 failed".encode() in result.stdout.splitlines(), result
        assert state(lib) == before
        assert not installer.git(lib, env, "status", "--porcelain")
        check_clients(bit, work, root, oid, installer)
        check_upgrade(bit, work, root, oid, installer, previous)


if __name__ == "__main__":
    main()
