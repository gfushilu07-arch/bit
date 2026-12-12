"""SUNB-45 acceptance with local Git inputs and an experimental bit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "bench")]
from lsp_protocol import Client, uri_of
from project_snapshot import git, isolated, package, project, run
from snapshot import discard, on_disk, prepare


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


def editor(bit, env, app, target):
    with patch.dict(os.environ, env, clear=True):
        client = Client(bit, app)
    try:
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(app), "name": "app"}]})
        client.send("initialized", {}, request=False)
        for file in ("main.goose", "tests/check_test.goose"):
            text = (app / file).read_text()
            uri = uri_of(app / file)
            client.send("textDocument/didOpen", {"textDocument": {
                "uri": uri, "languageId": "goose", "version": 1, "text": text}}, request=False)
            lines = text.splitlines()
            definition = client.request("textDocument/definition", {"textDocument": {"uri": uri},
                                        "position": {"line": len(lines) - 1, "character": lines[-1].index("value")}})
            assert definition and definition["uri"] == uri_of(target), (definition, client.published)
            assert not client.published[uri.lower()]
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def registry(bit, env, offline, work, extra, expected):
    # Reuse the exact same SHA-256 source through a SHA-1 registry index.
    index = work / "index"
    records = index / "packages/extra"
    records.mkdir(parents=True)
    git(env, index, "init", "-q", "--object-format=sha1")
    (index / "registry.json").write_text('{"format":1}\n')
    release = dict(name="extra", version="1.4.0", url=extra[1], objectFormat="sha256", commit=extra[2])
    (records / "1.4.0.json").write_text(json.dumps(release))
    git(env, index, "add", ".")
    git(env, index, "commit", "-qm", "registry")
    original, copy = work / "release", work / "release-copy"
    original.mkdir()
    (original / "bit.project").write_text('format = 2; name = "app"; entry = "main.goose";\n'
                                         f'registries = [["team", "{index.as_uri()}"]];\n'
                                         'releases = [["extra", "team", "1.4.0"]];\n')
    (original / "main.goose").write_text("import extra;\nfn main() { print(extra::value()); }\n")
    shutil.copytree(original, copy)
    run(env, original, bit, "lock")
    source = (original / "bit.lock").read_bytes()
    output = copy / "bit.lock"
    cache = Path(env["SUNBIT_CACHE_DIR"])
    with patch("os.link", side_effect=OSError("lock publication failed")):
        try:
            prepare(bit, original, cache, output, env)
        except OSError as e:
            assert "lock publication" in str(e)
        else:
            raise AssertionError("unexpected lock publication")
    assert not output.exists() and (original / "bit.lock").read_bytes() == source
    assert prepare(bit, original, cache, output, env) == {"extra": expected}
    graph = json.loads(output.read_bytes())["graph"]
    assert graph == json.loads(source)
    assert graph["packages"][0]["indexCommit"] == git(env, index, "rev-parse", "HEAD")
    run(offline, copy, bit, "check", "--locked", "--offline")


def check(bit, previous, work, disk):
    env = isolated(work)
    cache = Path(env["SUNBIT_CACHE_DIR"])
    leaf = package(env, work, "leaf", unusual=True)
    middle = package(env, work, "middle", child=leaf)
    dep = package(env, work, "dep", child=middle, native=True)
    extra = package(env, work, "extra", algorithm="sha256")
    app, snap = project(work, [dep])
    for root in (app, snap):
        config = root / "bit.project"
        config.write_text('format = 3; name = "app"; entry = "main.goose";\n'
                          f'git = {json.dumps([dep, extra])};\ntest_packages = ["extra"];\n')
        (root / "tests/check_test.goose").write_text(
            "import dep;\nimport extra;\nfn main() { assert(dep::value() + extra::value() == 2); }\n")
    run(env, app, previous or bit, "lock")
    original = (app / "bit.lock").read_bytes()
    output = snap / "bit.lock"
    offline = hide_git(env, work)
    flags = ("--locked", "--offline")
    run(offline, app, bit, "check", *flags, error=b"Git is required")
    # Unreviewed native packages continue to need their complete checkout.
    assert set(prepare(bit, app, cache, output, env)) == {"extra"}
    run(offline, snap, bit, "check", *flags, error=b"Git is required")
    output.unlink()

    def publish():
        return prepare(bit, app, cache, output, env, native={"dep"})

    hashes = publish()
    registry(bit, env, offline, work, extra, hashes["extra"])
    saved = output.read_bytes()
    graph = json.loads(saved)
    assert graph["graph"] == json.loads(original) and set(hashes) == {"dep", "extra"}
    for invalid in ({"dep": "../bad"}, {"absent": hashes["dep"]}, {}):
        output.write_text(json.dumps(dict(graph, sha256=invalid)))
        run(offline, snap, bit, "check", *flags, error=b"snapshot")
    output.write_bytes(saved)
    run(env, snap, bit, "lock", error=b"read-only graph")
    if previous:
        run(env, snap, previous, "check", *flags, error=b"lock")
        run(env, app, previous, "check", *flags)
    store = cache / "pkg/snap-v1"
    slot = store / hashes["dep"]
    root = slot / "src"
    path = root / "dep.goose"
    assert not path.stat().st_mode & 0o200
    assert not list(root.rglob(".git"))
    assert json.loads((slot / "gitlinks").read_bytes()) == {"sub": middle[2], "sub/sub": leaf[2]}
    assert not list(store.glob(".stage-*"))
    old_cache = cache / "pkg/locked"
    old_cache.rename(work / "disconnected")
    run(offline, snap, bit, "check", *flags)
    assert run(offline, snap, bit, "run", *flags).splitlines() == [b"1"]
    program = work / ("program" + bit.suffix)
    run(offline, snap, bit, "build", *flags, "-o", program)
    assert run(offline, snap, program).splitlines() == [b"1"]
    for backend in ("--native", "--jit"):
        assert b"1 passed, 0 failed" in run(offline, snap, bit, "test", *flags, backend)
    editor(bit, offline, snap, path)
    print("No Git checkout, CLI, JIT, native, tests and LSP passed", flush=True)

    # Move only the read-only sources. A filesystem that loses Unix modes
    # must fail even if every byte survives.
    moved = disk / "批次 cache"
    shutil.copytree(store, moved / "pkg/snap-v1", symlinks=True)
    settings = dict(offline, SUNBIT_CACHE_DIR="")
    run(settings, snap, bit, "cache", "dir", "--set", moved)
    copy = moved / "pkg/snap-v1" / slot.name / "src/dep.goose"
    changed = os.name != "nt" and copy.stat().st_mode & 0o111
    run(settings, snap, bit, "check", *flags, error=b"snapshot" if changed else None)
    run(settings, snap, bit, "cache", "dir", "--reset")
    print("Moved snapshot", "rejected changed modes" if changed else "verified", flush=True)

    def reject():
        run(offline, snap, bit, "check", *flags, error=b"snapshot for dep")
        assert output.read_bytes() == saved

    root.chmod(0o755)
    untracked = root / "extra"
    untracked.write_bytes(b"")
    reject()
    untracked.unlink()
    untracked.mkdir()
    reject()
    untracked.rmdir()
    if os.name != "nt":
        path.chmod(0o555)
        reject()
        path.chmod(0o444)
        inner = root / "sub/sub"
        inner.chmod(0o755)
        link = inner / "alias"
        link.unlink()
        link.symlink_to("leaf.goose")
        reject()
        link.unlink()
        link.symlink_to("exec")
        inner.chmod(0o555)
    for file in (root / "sub/sub/leaf.goose", slot / "gitlinks", path):
        data = file.read_bytes()
        stamp = file.stat().st_mtime_ns
        file.chmod(0o644)
        file.write_bytes(data[:-1] + b" ")
        os.utime(file, ns=(stamp, stamp))
        reject()
        file.write_bytes(data)
        file.chmod(0o444)
    run(offline, snap, bit, "check", *flags)

    # The cache cannot supply its own expected hash, even when an attacker
    # changes both the source and its adjacent inventory.
    data = path.read_bytes()
    path.chmod(0o644)
    path.write_bytes(data.replace(b"value", b"other"))
    links = slot / "gitlinks"
    links.chmod(0o644)
    links.write_bytes(b"{}")
    node = graph["graph"]["application"]["packages"][0]
    assert on_disk(node, slot) != hashes["dep"]
    reject()
    (work / "disconnected").rename(old_cache)
    with path.open("rb") as reader:
        with patch.object(Path, "rename", side_effect=OSError("interrupted publication")):
            try:
                publish()
            except OSError as e:
                assert "interrupted publication" in str(e)
            else:
                raise AssertionError("unexpected publication")
        assert not list(store.glob(".stage-*"))
        reject()
        with ThreadPoolExecutor(max_workers=3) as pool:
            assert all(h == hashes for h in pool.map(lambda _: publish(), range(3)))
        assert reader.read() == path.read_bytes()
    repaired = store / (slot.name + ".repair1") / "src/dep.goose"
    assert repaired.read_bytes() == data and not (store / (slot.name + ".repair2")).exists()
    run(offline, snap, bit, "check", *flags)
    editor(bit, offline, snap, repaired)
    # Another bucket may contain a copied URL marker. Search only the
    # compiler's bucket and stop at its first matching URL. Simulate a
    # collision by moving the checkout to the next slot before export.
    marker, = [p for p in old_cache.glob("*/*/url") if p.read_bytes() == extra[1].encode()]
    other = old_cache / "unrelated" / "0" / "url"
    other.parent.mkdir(parents=True)
    other.write_bytes(marker.read_bytes())
    marker.parent.rename(marker.parent.with_name("1"))
    marker.parent.mkdir()
    marker.write_bytes(b"different repository")

    # Readers select repair1 even without the original. A successful
    # re-export must therefore repair that selection, not recreate the base.
    slot.rename(store / "old snapshot")
    repaired.chmod(0o644)
    repaired.write_bytes(b"broken")
    reject()
    assert publish() == hashes and not slot.exists()
    second = store / (slot.name + ".repair2") / "src/dep.goose"
    assert second.read_bytes() == data and repaired.read_bytes() == b"broken"
    run(offline, snap, bit, "check", *flags)

    # Filling a gap can expose an even later damaged generation.
    second.chmod(0o644)
    second.write_bytes(b"broken")
    (store / (slot.name + ".repair4")).mkdir()
    reject()
    assert publish() == hashes and not list(store.glob(".stage-*"))
    run(offline, snap, bit, "check", *flags)
    assert (store / (slot.name + ".repair5") / "src/dep.goose").read_bytes() == data
    assert output.read_bytes() == saved and (app / "bit.lock").read_bytes() == original
    assert not (work / "trace").exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--disk", type=Path)
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="sb45-")).resolve()
    disk = Path(tempfile.mkdtemp(prefix="sb45-", dir=args.disk)).resolve()
    try:
        check(args.exe.resolve(), args.previous.resolve() if args.previous else None, work, disk)
    finally:
        discard(work)
        discard(disk)
    print("Snapshot checks passed")
