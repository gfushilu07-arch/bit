"""SUNB-51. Build real locks, then inspect portable source trees without Git."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

# Export, delivery and rollback share assertion-based fixtures, including
# commands whose results are checked inline. Never report a partial run.
if not __debug__:
    raise RuntimeError("vendor acceptance requires Python assertions: disable -O and PYTHONOPTIMIZE")

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))
from project_snapshot import git, isolated, package, run
from snapshot import checkout, discard, materialize
from vendor_format import blob_id, info, locked_sources, marker, object_id, source_directories, tree_entries, verify


def export_fixture(vendor, lock, nodes, env):
    # Only write new, private test fixtures. Never publish into a user project.
    sources, objects = vendor / "src", vendor / "objects"
    vendor.mkdir()
    sources.mkdir()
    objects.mkdir()
    (vendor / "FORMAT").write_bytes(marker(lock))

    def record(oid, kind, data):
        if kind == b"tree":
            tree_entries(data, len(oid))
        obj = objects / oid
        if obj.exists():
            assert obj.read_bytes() == data
        else:
            obj.write_bytes(data)

    slots = source_directories(nodes)
    for node in nodes:
        if node["kind"] == "path":
            continue
        target = sources / slots[node["commit"], node["url"]]
        if target.exists():
            continue
        target.mkdir()
        repo = checkout(Path(env["SUNBIT_CACHE_DIR"]), node)
        materialize(repo, node["commit"], target, dict(env, GIT_NO_LAZY_FETCH="1"), {}, {}, False, metadata=record)


def inventory(root, lock):
    # Compare with a trusted digest kept outside the portable directory.
    # Hash source paths, types, executable bits and bytes in a stable order.
    entries = []
    size = 0

    def visit(directory):
        nonlocal size
        info(directory, directory=True)
        for f in directory.iterdir():
            name = f.relative_to(root).as_posix()
            if f.is_dir():
                entries.append([name, "directory"])
                visit(f)
            else:
                mode = info(f).st_mode & 0o111
                data = f.read_bytes()
                size += len(data)
                entries.append([name, "file", mode, hashlib.sha256(data).hexdigest()])

    visit(root)
    payload = [hashlib.sha256(lock).hexdigest(), sorted(entries)]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest(), size


def reject(label, operation, reason):
    try:
        operation()
    except (ValueError, OSError) as error:
        assert reason in str(error), (label, error)
    else:
        raise AssertionError(f"unexpected acceptance: {label}")


def check_boundaries():
    def entry(name, mode=b"100644"):
        return mode + b" " + name + b"\0" + bytes(20)
    for leaf in (b".", b"..", b".Git", b".gitattributes", b"CON.txt", b"aux", b"A.", b"c:d", b"x/y", b"x\\y"):
        reject(leaf, lambda: tree_entries(entry(leaf), 40), "nonportable")
    reject("case collision", lambda: tree_entries(entry(b"A") + entry(b"a"), 40), "colliding")
    reject("equivalent names", lambda: tree_entries(entry("É".encode()) + entry("e\u0301".encode()), 40), "colliding")
    reject("link", lambda: tree_entries(entry(b"alias", b"120000"), 40), "unsupported mode")
    reject("native", lambda: tree_entries(entry(b"native.build"), 40), "native package")
    reject("short ID", lambda: tree_entries(entry(b"f")[:-1], 40), "truncated")
    reject("UTF-8", lambda: tree_entries(entry(b"\xff"), 40), "utf-8")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "blob"
        for data in (b"", bytes(range(256)) * 1024 + b"tail"):
            path.write_bytes(data)
            for width in (40, 64):
                assert blob_id(path, width) == object_id(b"blob", data, width)


def exercise(bit, work):
    env = isolated(work)
    env.update(GIT_AUTHOR_DATE="2026-12-12T00:00:00Z", GIT_COMMITTER_DATE="2026-12-12T00:00:00Z")
    repos = work / "repos"
    repos.mkdir()

    def parent(name, child):
        # Keep machine-specific URLs in the project lock only.
        node = package(env, repos, name, child=child)
        repo = repos / name
        git(env, repo, "config", "-f", ".gitmodules", "submodule.sub.url", "../" + child[0])
        git(env, repo, "commit", "-qam", "relative submodule")
        node[2] = git(env, repo, "rev-parse", "HEAD")
        return node

    leaf = package(env, repos, "leaf")
    middle = parent("middle", leaf)
    direct = parent("direct", middle)
    extra = package(env, repos, "extra", algorithm="sha256")
    helper = package(env, repos, "helper")
    (repos / "helper/helper.goose").write_bytes(
        b"import extra;\nnamespace helper;\nfn value() -> i32 { return extra::value() + 1; }\n")
    git(env, repos / "helper", "commit", "-qam", "use shared release")
    helper[2] = git(env, repos / "helper", "rev-parse", "HEAD")

    index = repos / "index"
    records = index / "packages/extra"
    records.mkdir(parents=True)
    git(env, index, "init", "-q", "--object-format=sha1")
    (index / "registry.json").write_text('{"format":1}\n')
    release = dict(name="extra", version="1.4.0", url=extra[1], objectFormat="sha256", commit=extra[2])
    (records / "1.4.0.json").write_text(json.dumps(release))
    git(env, index, "add", ".")
    git(env, index, "commit", "-qm", "release")
    index_oid = git(env, index, "rev-parse", "HEAD")

    reports = {}
    for version in (1, 2, 3):
        # Keep both generations of the same registry consumer for replay.
        app = work / ("git-app" if version == 1 else "registry-app")
        app.mkdir(exist_ok=True)
        (app / "tests").mkdir(exist_ok=True)
        name = "direct" if version == 1 else "extra"
        project = app / "bit.project"
        config = f'format = {version}; name = "{app.name}"; entry = "main.goose";\n'
        if version == 1:
            config += f'git = {json.dumps([direct])};\n'
        else:
            config += (f'registries = [["team", "{index.as_uri()}"]];\n'
                       'releases = [["extra", "team", "1.4.0"]];\n')
        if version == 3:
            config += f'git = {json.dumps([helper])};\ntest_packages = ["helper"];\n'
        project.write_bytes(config.encode())
        main = f"import {name};\nfn main() {{ print({name}::value()); }}\n"
        test = ("import helper;\nfn main() { assert(helper::value() == 2); }\n" if version == 3 else
                f"import {name};\nfn main() {{ assert({name}::value() == 1); }}\n")
        (app / "main.goose").write_bytes(main.encode())
        (app / "tests/value_test.goose").write_bytes(test.encode())
        run(env, app, bit, "lock")
        lock, nodes = locked_sources(bit, project, env)
        assert json.loads(lock)["format"] == version
        by_name = {node["name"]: node for node in nodes}
        assert by_name[name]["commit"] == (direct if version == 1 else extra)[2]
        if version > 1:
            assert by_name[name]["indexCommit"] == index_oid and by_name[name]["version"] == "1.4.0"
        if version == 3:
            assert by_name["extra"]["scopes"] == {"application": "direct", "tests": "transitive"}
            assert by_name["helper"]["scopes"] == {"tests": "direct"}
        flags = ("--locked", "--offline")
        output = run(env, app, bit, "run", *flags).strip()
        assert output == b"1"
        program = work / (f"ordinary{version}" + (".exe" if os.name == "nt" else ""))
        run(env, app, bit, "build", *flags, "-o", program)
        assert run(env, work, program).strip() == output
        tests = {}
        for backend in ("jit", "native"):
            summary = run(env, app, bit, "test", "--" + backend, *flags).decode().strip()
            assert "1 passed, 0 failed" in summary, summary
            tests[backend] = summary.splitlines()[-1]

        case = work / f"format{version}"
        shutil.copytree(app, case, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        vendor = case / "vendor"
        inputs = {p: p.read_bytes() for p in case.rglob("*") if p.is_file()}
        run(env, work, bit, "vendor", "--locked", "--offline", "--project", case / "bit.project")
        assert (case / "bit.project").read_bytes() == config.encode()
        source_count, proofs = verify(vendor, lock, nodes)
        assert source_count == (2 if version == 3 else 1)
        assert proofs == {1: 6, 2: 2, 3: 4}[version]
        source_hash, source_bytes = inventory(vendor / "src", lock)
        proof_bytes = sum(p.stat().st_size for p in (vendor / "objects").iterdir())
        replica = case / "second export"
        run(env, work, bit, "vendor", "--locked", "--project", case / "bit.project", "--output", replica.name)
        reference = case / "reference"
        export_fixture(reference, lock, nodes, env)
        assert inventory(replica, lock) == inventory(vendor, lock) == inventory(reference, lock)
        discard(reference)
        assert all(repos.as_uri().encode() not in f.read_bytes() for f in vendor.rglob("*") if f.is_file())
        discard(replica)
        assert all(p.read_bytes() == data for p, data in inputs.items())
        assert (app / "bit.lock").read_bytes() == (case / "bit.lock").read_bytes() == lock
        reports[version] = dict(lock_sha256=hashlib.sha256(lock).hexdigest(), lock_bytes=len(lock), packages=nodes,
                                output=output.decode(), tests=tests, sources=source_count, proofs=proofs,
                                independent_sha256=source_hash, source_bytes=source_bytes, proof_bytes=proof_bytes)
        print(f"format {version}: {len(lock)} lock bytes, {source_count} roots, {proofs} proofs, "
              f"output {output.decode()}, JIT/native tests passed", flush=True)

    # With no index available, a compatible range must retain its selection.
    # A fresh package cache exercises the locked fetch, not just reuse.
    index.rename(repos / "retired-index")
    ranged = work / "ranged"
    shutil.copytree(work / "format3", ranged, ignore=shutil.ignore_patterns("vendor"))
    project = ranged / "bit.project"
    config = project.read_bytes().replace(b'"1.4.0"', b'"~1.4.0"')
    assert b'~1.4.0' in config
    project.write_bytes(config)
    run(dict(env, SUNBIT_CACHE_DIR=str(work / "fresh")), ranged, bit, "vendor", "--locked")
    assert (ranged / "bit.lock").read_bytes() == lock and project.read_bytes() == config
    assert inventory(ranged / "vendor", lock) == inventory(work / "format3/vendor", lock)
    discard(work / "fresh")

    # The reader must work with the ordinary compiler, outside the project,
    # with both the original repos and the producer's cache gone.
    repos.rename(work / "retired-repos")
    Path(env["SUNBIT_CACHE_DIR"]).rename(work / "retired-cache")
    trace = work / "git.trace"
    offline = dict(env, PATH=str(work / "no-tools"), GIT_ALLOW_PROTOCOL="", GIT_TRACE2_EVENT=trace.as_posix(),
                   SUNBIT_HOME=str(work / "clean-home"), SUNBIT_CACHE_DIR=str(work / "clean-cache"))
    assert not shutil.which("git", path=offline["PATH"])

    def read(case, *options, error=None):
        return run(offline, work, sys.executable, BENCH / "vendor_format.py", "--exe", bit,
                   "--project", case / "bit.project", *options, error=error)

    for version in reports:
        case = work / f"format{version}"
        assert b"verified" in read(case)
        assert reports[version]["lock_sha256"] == hashlib.sha256((case / "bit.lock").read_bytes()).hexdigest()
    moved = work / "format3" / "source copy"
    (work / "format3/vendor").rename(moved)
    assert b"verified" in read(work / "format3", "--vendored", moved.name)
    moved.rename(work / "format3/vendor")
    read(work / "format3", "--vendored", "../format2/vendor", error=b"bit.lock mismatch")
    assert not trace.exists() and not Path(offline["SUNBIT_CACHE_DIR"]).exists()
    print("Original locks verified offline with no Git, source repository or populated cache", flush=True)

    case = work / "format1"
    vendor = case / "vendor"
    root = vendor / "src" / direct[2]
    lock = (case / "bit.lock").read_bytes()

    def inspect():
        return verify(vendor, lock, reports[1]["packages"])

    header = vendor / "FORMAT"
    header.write_bytes(marker(lock).replace(b"v1", b"v2"))
    reject("unknown version", inspect, "unsupported vendor format")
    header.write_bytes(marker(lock) + b"\n")
    reject("trailing data", inspect, "bit.lock mismatch")
    header.write_bytes(marker(lock))
    unused = vendor / "objects" / ("0" * 40)
    unused.write_bytes(b"")
    reject("extra object", inspect, "extra")
    unused.unlink()
    submodule = vendor / "objects" / leaf[2]
    raw_commit = submodule.read_bytes()
    submodule.unlink()
    reject("missing submodule commit", inspect, leaf[2])
    submodule.write_bytes(raw_commit)
    nested = root / "sub/sub/leaf.goose"
    data = nested.read_bytes()
    nested.chmod(0o644)
    nested.write_bytes(data.replace(b"return 1", b"return 9"))
    reject("nested gitlink", inspect, "blob differs")
    nested.write_bytes(data)
    nested.rename(nested.with_suffix(".lost"))
    reject("renamed file", inspect, "missing")
    nested.with_suffix(".lost").rename(nested)
    (root / "more").mkdir()
    reject("extra directory", inspect, "extra")
    (root / "more").rmdir()
    if os.name != "nt":
        nested.chmod(0o755)
        reject("mode", inspect, "execute bits")
        nested.chmod(0o644)
        nested.unlink()
        nested.symlink_to(root / "direct.goose")
        reject("symbolic link", inspect, "file type")
        nested.unlink()
        nested.write_bytes(data)
        nested.chmod(0o644)
    inspect()

    # Keep a replayable negative fixture. Recalculate everything a producer
    # could store inside the export, while the original commit remains pinned.
    good = work / "format3"
    bad = work / "changed"
    shutil.copytree(good, bad)
    vendor = bad / "vendor"
    oid = extra[2]
    source = vendor / "src" / oid / "extra.goose"
    old = source.read_bytes()
    modified = old.replace(b"return 1", b"return 9")
    assert old != modified and len(old) == len(modified)
    source.chmod(0o644)
    stamp = source.stat()
    source.write_bytes(modified)
    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    read(bad, error=b"blob differs")

    objects = vendor / "objects"
    commit = objects / oid
    original = commit.read_bytes()
    tree = objects / original.split(b"\n", 1)[0][5:].decode()
    before = bytes.fromhex(object_id(b"blob", old, len(oid)))
    after = bytes.fromhex(object_id(b"blob", modified, len(oid)))
    raw = tree.read_bytes()
    assert raw.count(before) == 1
    new_tree = raw.replace(before, after)
    tree.write_bytes(new_tree)
    read(bad, error=b"tree does not match")
    new_tree_id = object_id(b"tree", new_tree, len(oid))
    tree.rename(objects / new_tree_id)
    commit.write_bytes(original.replace(tree.name.encode(), new_tree_id.encode(), 1))
    read(bad, error=b"commit does not match")
    original_lock = (good / "bit.lock").read_bytes()
    assert original_lock == (bad / "bit.lock").read_bytes()
    trusted = reports[3]["independent_sha256"]
    assert inventory(good / "vendor/src", original_lock)[0] == trusted
    new_digest, new_size = inventory(vendor / "src", original_lock)
    assert new_digest != trusted and new_size == reports[3]["source_bytes"]
    assert not trace.exists()
    (work / "report.json").write_text(json.dumps(reports, indent=2) + "\n")
    print("Rejected changed submodule, wrong lock, entries and coordinated source/tree/commit edits", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--keep", type=Path, help="create a new directory with replayable fixtures and report.json")
    args = parser.parse_args()
    check_boundaries()
    if args.keep:
        args.keep.mkdir()
        exercise(args.exe.resolve(), args.keep.resolve())
    else:
        work = Path(tempfile.mkdtemp(prefix="sb51-")).resolve()
        try:
            exercise(args.exe.resolve(), work)
        finally:
            discard(work)
