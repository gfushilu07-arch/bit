"""From signed Git publication to four independent applications over loopback HTTPS."""
import argparse
import filecmp
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from registry_lab import Registry
from registry_handoff import PAIRS, checksums, inputs
from registry_https import fixture
from registry_mirrors import WIDTH_TEST, manifest
from setup_sqlite_projects import CONTRACT
from packidx_cli import make_index
from lsp_protocol import Client, uri_of

LOCKED = ("--locked", "--offline")


def definition(bit, app, env, package, oid):
    entry = app / "main.goose"
    code = entry.read_text()
    function = "::open" if package == "packindex" else "::bind_text"
    line, text = next((n, t) for n, t in enumerate(code.splitlines()) if package + function in t)
    with patch.dict(os.environ, env, clear=True):
        client = Client(bit, app)
    try:
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(app), "name": app.name}]})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {"uri": uri_of(entry), "languageId": "goose",
                    "version": 1, "text": code}}, request=False)
        result = client.request("textDocument/definition", {"textDocument": {"uri": uri_of(entry)},
                                "position": {"line": line, "character": text.index(function) + 2}})
        cached, = Path(env["SUNBIT_CACHE_DIR"]).glob(f"pkg/locked/*/*/sha1/{oid}/{package}.goose")
        assert result and result["uri"] == uri_of(cached), result
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def state(app):
    return tuple((app / name).read_bytes() for name in ("bit.project", "bit.lock", "main.goose"))


def offline(env):
    return dict(env, GIT_ALLOW_PROTOCOL="")


def install(lab, name, package, oid, head, site):
    app, server, bit = lab.root / name, lab.server, lab.bit
    env = lab.client(name, site)

    def cli(*args):
        return lab.run(bit, *args, cwd=app, scope=env)

    lab.init(app)
    cli("init")
    shutil.copyfile(ROOT / "examples" / name / "main.goose", app / "main.goose")
    (app / "tests").mkdir()
    if package == "packindex":
        (app / "tests/width_test.goose").write_text(WIDTH_TEST)
    else:
        shutil.copyfile(ROOT / "examples/blobput/sqlite" / CONTRACT, app / CONTRACT)
    server.visits.clear()
    lookup = (package, "--index", lab.url, "--json")
    found = json.loads(cli("search", *lookup))
    info = json.loads(cli("info", *lookup))
    assert found["results"] == info["results"] and info["indexCommit"] == head
    assert set(server.visits) == {lab.index.name, lab.copies[site].name}, server.visits
    assert info["add"][-2:] == ["--version", "1.4.0"]
    cli(*info["add"][1:])
    cli("lock")
    assert set(server.visits) == {lab.index.name, lab.copies[site].name, package + ".git"}
    saved = state(app)
    item, = json.loads(saved[1])["packages"]
    assert item == dict(name=package, kind="release", registry=lab.url, indexCommit=head,
                        version="1.4.0", url=server.base + package + ".git", objectFormat="sha1",
                        commit=oid, requires=[])
    lab.git(app, "add", "--force", "bit.project", "bit.lock", "main.goose", "tests")
    lab.git(app, "commit", "-qm", "Initial pinned app")
    cold = lab.client(name + "-cold", 1 - site)
    server.visits.clear()
    lab.run(bit, "fetch", "--locked", cwd=app, scope=cold)
    assert set(server.visits) == {package + ".git"}
    server.visits.clear()
    local = offline(cold)
    graph = json.loads(lab.run(bit, "deps", "--json", *LOCKED, cwd=app, scope=local))
    node, = graph["packages"]
    assert all(node[k] == v for k, v in item.items() if k != "requires"), node
    definition(bit, app, local, package, oid)
    for mode in ("--jit", "--native"):
        assert lab.run(bit, "test", *LOCKED, mode, cwd=app, scope=local).splitlines()[-1:] == ["1 passed, 0 failed"]
    if name == "packstat":
        lab.run(bit, "vendor", *LOCKED, cwd=app, scope=local)
        clean = offline(lab.client("vendored"))
        lab.run(bit, "check", "--vendored", cwd=app, scope=clean)
        assert lab.run(bit, "test", "--vendored", cwd=app, scope=clean).splitlines()[-1:] == ["1 passed, 0 failed"]
    elif package == "sqlite":
        lab.run(bit, "vendor", *LOCKED, cwd=app, scope=local, error=b"native package sqlite.build")
    assert not server.visits and state(app) == saved
    return app, env, item


def outputs(lab, clients):
    idx, entries = make_index(lab.root, "sha256", dict(lab.server.env, GIT_ALLOW_PROTOCOL="file"))
    oid, offset = next(iter(entries.items()))
    db, data = lab.root / "test.db", lab.root / "bytes"
    data.write_bytes(b"\x00\xff")
    for name, args, expected in [
        ("packstat", ["sha256", idx], f"format sha256\nobjects 24\nwide_offsets 24\nindex_bytes {idx.stat().st_size}"),
        ("packwhere", [oid, idx], f"{idx}\t{offset.decode()}"),
        ("blobput", [db, "sample", data], "1"),
        ("blobget", [db, "sample"], "blob AP8="),
    ]:
        app, env, _ = clients[name]
        actual = lab.run(lab.bit, "run", *LOCKED, "--", *args, cwd=app, scope=offline(env))
        assert actual == expected, (actual, expected)
        print(name, actual.replace(str(idx), "sample.idx").replace("\n", " "))


def scopes(lab, first, newer):
    server = lab.server
    case = lab.root / "scopes"
    (case / "tests").mkdir(parents=True)
    env = lab.client("scopes")
    cfg = case / "bit.project"
    cfg.write_text(manifest("tests", index=lab.url))
    entry = case / "main.goose"
    entry.write_text("fn main() {}\n")
    (case / "tests/width_test.goose").write_text(WIDTH_TEST)
    lab.run(lab.bit, "lock", cwd=case, scope=env)
    graph = json.loads((case / "bit.lock").read_bytes())
    assert not graph["application"]["packages"] and graph["tests"]["packages"][0]["commit"] == first
    assert lab.run(lab.bit, "test", *LOCKED, cwd=case, scope=offline(env)).splitlines()[-1:] == ["1 passed, 0 failed"]
    # A path dependency has its own source requirement for the direct package.
    (case / "local").mkdir()
    mid = case / "local/mid.goose"
    cfg.write_text(manifest("scopes", index=lab.url) + 'paths = [["mid","local"]];\n')
    entry.write_text("import packindex;\nimport mid;\nfn main() {}\n")
    mid.write_text(f'namespace mid;\nimport packindex from "{server.base}packindex.git@{first}";\n')
    lab.run(lab.bit, "lock", cwd=case, scope=env)
    before = state(case)
    mid.write_text(mid.read_text().replace(first, newer))
    lab.run(lab.bit, "lock", cwd=case, scope=env, error=b"conflicting commits for packindex")
    assert state(case) == before
    # A different registry may use the same name and version.
    private = lab.root / "private.git"
    lab.init(private)
    (private / "registry.json").write_text('{"format":1}\n')
    path = private / "packages/packindex/1.4.0.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(name="packindex", version="1.4.0", url=server.base + "packindex.git",
                                    commit=newer, objectFormat="sha1")))
    lab.commit(private, "Independent team release")
    for site, commit in [(private.name, newer), (lab.index.name, first)]:
        result = lab.run(lab.bit, "info", "packindex", "--index", server.base + site,
                         "--version", "1.4.0", "--json", scope=env)
        assert json.loads(result)["results"][0]["commit"] == commit
    print("Test-only release, transitive conflict and private identity verified")


def upgrades(lab, client, previous):
    app, env, item = client
    first = item["commit"]
    original = state(app)
    def run(*args, **kwargs):
        return lab.run(lab.bit, *args, cwd=app, scope=env, **kwargs)

    # Old drivers may use a different cache layout. Prepare their own
    # rollback cache from the original lock before adopting the update.
    rollback = [(lab.bit, offline(env))]
    if previous:
        earlier = lab.client("previous")
        lab.run(previous, "fetch", "--locked", cwd=app, scope=earlier)
        assert state(app) == original
        rollback.append((previous, offline(earlier)))
    good = lab.author("packindex", "1.4.2")
    lab.sync(lab.submit("packindex", "1.4.2", good))
    scopes(lab, first, good)
    run("lock")
    assert state(app) == original
    # The application explicitly opts into a range. Preserve the first lock.
    (app / "bit.project").write_text(manifest("packstat", version="^1.4.0", index=lab.url))
    run("lock")
    assert state(app)[1] == original[1]
    before = state(app)
    preview = run("upgrade", "packindex")
    token = re.search(r"^preview ([a-f0-9]+)\r?$", preview, re.M)
    assert token and good in preview and state(app) == before, repr(preview)
    run("upgrade", "packindex", "--apply", token[1])
    adopted = state(app)
    assert json.loads(adopted[1])["packages"][0]["commit"] == good
    bad = lab.author("packindex", "1.6.0", broken=True)
    lab.sync(lab.submit("packindex", "1.6.0", bad))
    run("lock")
    assert state(app) == adopted
    rejected = run("upgrade", "packindex", error=b"FAIL tests/width_test.goose")
    assert all(s in rejected for s in ("check: passed", "build: passed", "test jit: failed", "test native: failed"))
    assert "--apply" not in rejected and state(app) == adopted
    for name, data in zip(("bit.project", "bit.lock", "main.goose"), original):
        (app / name).write_bytes(data)
    local = offline(env)
    for compiler, cache in rollback:
        lab.run(compiler, "check", *LOCKED, cwd=app, scope=cache)
        assert lab.run(compiler, "test", *LOCKED, "--jit", cwd=app, scope=cache).splitlines()[-1:] == ["1 passed, 0 failed"]
        assert state(app) == original
    print("Explicit 1.4.2 applied, incompatible 1.6.0 refused, 1.4.0 restored",
          lab.run(previous, "version") if previous else "(current toolchain only)")
    for version in ("1.6.0", "1.4.0"):
        head = lab.submit("packindex", version)
    lab.sync(head)
    run("lock", "--update", "packindex", error=b"was withdrawn")
    assert state(app) == original
    fresh = lab.root / "new"
    fresh.mkdir()
    (fresh / "bit.project").write_text(manifest("fresh", version="^1.4.0", index=lab.url))
    (fresh / "main.goose").write_bytes(original[2])
    lab.run(lab.bit, "lock", cwd=fresh, scope=lab.client("fresh", 1))
    assert json.loads((fresh / "bit.lock").read_bytes())["packages"][0]["commit"] == good
    server = lab.server
    server.visits.clear()
    lab.run(lab.bit, "fetch", "--locked", cwd=app, scope=lab.client("old"))
    assert set(server.visits) == {"packindex.git"}
    server.offline.add("packindex.git")
    lab.run(lab.bit, "fetch", "--locked", cwd=app, scope=lab.client("absent"), error=first.encode())
    server.visits.clear()
    assert lab.run(lab.bit, "test", *LOCKED, cwd=app, scope=local).splitlines()[-1:] == ["1 passed, 0 failed"]
    assert not server.visits and state(app) == original
    return good, bad


def exercise(bit, work, server, previous, handoff):
    lab = Registry(bit, work, server)
    clients, sources = {}, {}
    for package in PAIRS:
        oid = sources[package] = lab.author(package, "1.4.0")
        head = lab.submit(package, "1.4.0", oid)
    lab.sync(head)
    for package, names in PAIRS.items():
        for site, name in enumerate(names):
            clients[name] = install(lab, name, package, sources[package], head, site)
        assert clients[names[0]][2] == clients[names[1]][2]
    outputs(lab, clients)
    if handoff:
        # Capture 1.4.0 before the author advances main. Export only after rollback passes.
        if handoff.exists():
            raise FileExistsError(handoff)
        for package in PAIRS:
            lab.git(work / (package + ".git"), "bundle", "create", work / (package + ".bundle"), "refs/heads/main")
    good, bad = upgrades(lab, clients["packstat"], previous)
    lab.check_inventory(*sources.values(), good, bad)
    if handoff:
        with TemporaryDirectory(dir=handoff.parent) as tmp:
            stage = Path(tmp) / "apps"
            for rel in inputs():
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / rel, stage / rel)
            receipt = checksums(stage)
            (stage / "SHA256SUMS").write_bytes(receipt)
            if handoff.exists():
                raise FileExistsError(handoff)
            stage.rename(handoff)
            print("SHA256SUMS", hashlib.sha256(receipt).hexdigest())
    print("Withdrawal, empty cache, unavailable author, warm rollback and main-only object inventories passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--previous", type=Path, help="additional earlier toolchain for offline rollback")
    parser.add_argument("--handoff", type=Path, help="export four apps and two author bundles to a new directory")
    args = parser.parse_args()
    if args.previous and filecmp.cmp(args.previous, args.exe, shallow=False):
        parser.error("supply a different compiler for --previous")
    print("Node on PATH", bool(shutil.which("node")))
    with TemporaryDirectory(prefix="sunbit delivery ") as tmp:
        work = Path(tmp).resolve()
        with fixture(work) as server:
            exercise(args.exe.resolve(strict=True), work, server,
                     args.previous.resolve(strict=True) if args.previous else None,
                     args.handoff.absolute() if args.handoff else None)
