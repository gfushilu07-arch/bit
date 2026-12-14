"""Exercise locked mirror consumers, retries and nested sources using real Git."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test"), str(ROOT / "scripts")]
from lsp_protocol import Client, uri_of
from registry_https import fixture


def definition(bit, app, env, expected, *args):
    with patch.dict(os.environ, env, clear=True):
        client = Client(bit, app, *args)
    try:
        doc = app / "main.goose"
        code = doc.read_text()
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(app), "name": "app"}],
                       "initializationOptions": {"entryFiles": [str(doc)]}})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri_of(doc), "languageId": "goose", "version": 1, "text": code}}, request=False)
        result = client.request("textDocument/definition", {"textDocument": {"uri": uri_of(doc)},
                                "position": {"line": 1, "character": code.splitlines()[1].index("answer")}})
        assert result and result["uri"] == uri_of(expected), (result, client.published)
        assert not client.published.get(uri_of(doc).lower()), client.published
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def check(bit, work, server):
    run, env, visits = server.run, server.env, server.visits
    base, origin, oid = server.base, server.origin, server.oid
    app = work / "app"
    app.mkdir()
    code = "import dep;\nfn main() { assert(dep::answer() == 42); }\n"
    (app / "main.goose").write_text(code)
    (app / "tests").mkdir()
    (app / "tests/dep_test.goose").write_text(code)
    project, lock = app / "bit.project", app / "bit.lock"
    header = 'name = "app"; entry = "main.goose";\n'

    def git(directory, *args):
        return run("git", "-c", "user.name=Sunbit", "-c", "user.email=test@example.invalid",
                   *args, cwd=directory)

    def cli(*args, **kwargs):
        return run(bit, *args, cwd=app, **kwargs)

    def route(source, *targets, kind="source", allow=False):
        args = [arg for target in targets for arg in ("--to", base + target + ".git")]
        cli("registry", "mirror", "set", "--kind", kind, "--from", source,
            *args, *(["--allow-origin"] if allow else []))

    def commit(directory):
        git(directory, "add", ".")
        git(directory, "commit", "-qm", "fixture")
        return git(directory, "rev-parse", "HEAD")

    index = work / "index.git"
    package = index / "packages/dep"
    package.mkdir(parents=True)
    git(index, "init", "-q", "--template=", "--object-format=sha1")
    (index / "registry.json").write_text('{"format":1}\n')
    (package / "1.4.0.json").write_text(json.dumps(dict(name="dep", version="1.4.0", url=origin,
                                                        objectFormat="sha1", commit=oid)))
    commit(index)
    project.write_text('format = 2; ' + header + f'registries = [["team", "{base}index.git"]];\n'
                       'releases = [["dep", "team", "1.4.0"]];\n')
    cli("lock")
    saved = project.read_bytes(), lock.read_bytes()
    assert set(visits) == {"index.git", "origin.git"}, visits
    graph = cli("deps", "--locked", "--offline", "--json")
    server.offline.update(("origin.git", "index.git"))
    route(base + "index.git", "denied", kind="index")
    route(origin, "copy", "denied")
    cache = work / "cold"
    cold = dict(env, SUNBIT_CACHE_DIR=str(cache))
    offline = dict(cold, GIT_ALLOW_PROTOCOL="")

    def measure(label, scope, *args):
        trace = work / (label + ".jsonl")
        visits.clear()
        cli(*args, scope=dict(scope, GIT_TRACE2_EVENT=trace.as_posix()))
        events = map(json.loads, trace.read_bytes().splitlines()) if trace.exists() else []
        commands = [e["argv"] for e in events if e["event"] == "start" and "/" not in e["sid"]]
        print(f"{label}: git={len(commands)} https={len(visits)}")
        assert (project.read_bytes(), lock.read_bytes()) == saved
        return commands

    calls = measure("cold", cold, "fetch", "--locked")
    assert set(visits) == {"copy.git"} and sum("fetch" in c for c in calls) == 1, (calls, visits)
    cold_requests = len(visits)
    path, = cache.rglob("dep.goose")
    warm = measure("warm", offline, "check", "--locked", "--offline")
    assert not visits and warm and not any("fetch" in c or "ls-remote" in c for c in warm)
    route(origin, "denied", "redirect", "missing")
    cli("fetch", "--locked", scope=cold)
    assert not visits
    assert cli("deps", "--locked", "--offline", "--json", scope=offline) == graph
    after = measure("switched", offline, "check", "--locked", "--offline")
    assert after == warm and not visits and list(cache.rglob("dep.goose")) == [path]
    assert "1 passed" in cli("test", "--locked", "--offline", "--jit", scope=offline)
    binary = work / ("app-bin" + bit.suffix)
    cli("build", "--locked", "--offline", "-o", binary, scope=offline)
    run(binary, scope=offline)
    definition(bit, app, offline, path)
    cli("vendor", "--locked", "--offline", scope=offline)
    assert not visits
    exported, = (app / "vendor/src").glob("*/dep.goose")
    assert exported.read_bytes() == path.read_bytes()
    empty = dict(offline, SUNBIT_CACHE_DIR=str(work / "empty"))
    assert not measure("vendored", empty, "check", "--vendored")
    definition(bit, app, empty, exported, "--vendored")
    assert not visits
    print("Offline: test, native binary, LSP and vendored definitions used the pinned source")

    # A mismatching object format stops at that mirror, even with a good second copy.
    server.repo("wide.git", 42, "sha256")
    route(origin, "wide", "copy", allow=True)
    visits.clear()
    bad = dict(env, SUNBIT_CACHE_DIR=str(work / "bad-format"))
    cli("fetch", "--locked", scope=bad, error=oid.encode())
    assert set(visits) == {"wide.git"} and not list((work / "bad-format").rglob("dep.goose")), visits
    assert (project.read_bytes(), lock.read_bytes()) == saved and path.is_file()

    # Stop the driver during a live request. Release Git after a second writer
    # has started. At most one successor may download the same checkout.
    route(origin, "slow")
    recovery = work / "recovery"
    retry = dict(env, SUNBIT_CACHE_DIR=str(recovery))
    visits.clear()
    cmd = [bit, "fetch", "--locked"]
    first = subprocess.Popen(cmd, cwd=app, env=retry, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert server.paused.wait(15) and first.poll() is None
        assert not list(recovery.rglob("dep.goose"))
        first.kill()
        first.wait(timeout=10)
        route(origin, "copy")
        with ThreadPoolExecutor(2) as pool:
            waiting = [pool.submit(cli, "fetch", "--locked", scope=retry) for _ in range(2)]
            server.resume.set()
            for future in waiting:
                future.result()
    finally:
        server.resume.set()
        if first.poll() is None:
            first.kill()
            first.wait()
    recovered, = recovery.rglob("dep.goose")
    assert recovered.parent.name == oid and recovered.read_bytes() == path.read_bytes()
    assert not list(recovery.rglob("*.tmp"))
    assert [x for x, _ in groupby(visits)] == ["slow.git", "copy.git"], visits
    assert visits.count("copy.git") == cold_requests, visits
    assert (project.read_bytes(), lock.read_bytes()) == saved
    cli("check", "--locked", "--offline", scope=dict(retry, GIT_ALLOW_PROTOCOL=""))
    print("Interrupted cold fetch recovered with two writers and one checkout")

    def direct(url, rev):
        project.write_text('format = 1; ' + header + f'git = [["dep", "{url}", "{rev}"]];\n')

    # The origin selects a tag. A replica advertising another tag cannot
    # influence that selection, even when it is tried first for the object.
    direct(origin, "1.4.0")
    route(origin, "missing", "copy")
    visits.clear()
    cli("lock", error=b"full commit")
    assert not visits and lock.read_bytes() == saved[1]
    server.offline.remove("origin.git")
    route(origin, "missing", "copy", allow=True)
    cli("lock", scope=dict(env, SUNBIT_CACHE_DIR=str(work / "tag")))
    assert json.loads(lock.read_bytes())["packages"][0]["commit"] == oid
    assert [x for x, _ in groupby(visits)] == ["origin.git", "missing.git", "copy.git"], visits

    child = work / "child-copy.git"
    parent = work / "top-copy.git"
    leaf = work / "leaf-copy.git"
    for repo in (leaf, child, parent):
        repo.mkdir()
        git(repo, "init", "-q", "--template=", "--object-format=sha1")
    (leaf / "code.goose").write_text("namespace helpers;\nfn answer() -> i32 { return 42; }\n")
    leaf_id = commit(leaf)

    def link(directory, name, url, target):
        (directory / ".gitmodules").write_text(f'[submodule "logical.{name}"]\npath = {name}\nurl = {url}\n')
        git(directory, "add", ".")
        git(directory, "update-index", "--add", "--cacheinfo", f"160000,{target},{name}")
        git(directory, "commit", "-qm", "pin " + name)
        return git(directory, "rev-parse", "HEAD")

    child_id = link(child, "inner", base + "leaf.git", leaf_id)
    (parent / "dep.goose").write_text("namespace dep;\nimport .sub.inner.code;\n"
                                      "fn answer() -> i32 { return helpers::answer(); }\n")
    parent_id = link(parent, "sub", "../child.git", child_id)
    canonical = base + "org/parent.git"
    direct(canonical, parent_id)
    route(canonical, "top-copy", allow=True)
    prior = project.read_bytes(), lock.read_bytes()
    for source, target, seen in (("org/child.git", "child-copy", ["top-copy.git"]),
                                 ("leaf.git", "leaf-copy", ["top-copy.git", "child-copy.git"])):
        visits.clear()
        cli("lock", error=(base + source).encode(), scope=cold)
        assert [x for x, _ in groupby(visits)] == seen, visits
        assert (project.read_bytes(), lock.read_bytes()) == prior
        assert not list(cache.rglob(parent_id))
        route(base + source, target)
    route(base + "leaf.git", "missing")
    visits.clear()
    cli("lock", error=leaf_id.encode(), scope=cold)
    assert [x for x, _ in groupby(visits)] == ["top-copy.git", "child-copy.git", "missing.git"]
    assert not list(cache.rglob(parent_id)) and (project.read_bytes(), lock.read_bytes()) == prior
    route(base + "leaf.git", "leaf-copy")
    visits.clear()
    cli("lock", scope=cold)
    assert [x for x, _ in groupby(visits)] == ["top-copy.git", "child-copy.git", "leaf-copy.git"]
    checkout, = cache.rglob(parent_id)
    for directory, url, target in ((checkout, canonical, parent_id), (checkout / "sub", base + "org/child.git", child_id),
                                   (checkout / "sub/inner", base + "leaf.git", leaf_id)):
        assert git(directory, "config", "--local", "--get", "remote.origin.url") == url
        assert git(directory, "rev-parse", "HEAD") == target
    for url in (canonical, base + "org/child.git", base + "leaf.git"):
        cli("registry", "mirror", "remove", "--kind", "source", "--from", url)
    visits.clear()
    cli("run", "--locked", "--offline", scope=offline)
    cli("vendor", "--locked", "--offline", "--output", "nested", scope=offline)
    cli("check", "--vendored=nested", scope=empty)

    def changed_origin():
        git(checkout / "sub/inner", "remote", "set-url", "origin", base + "wrong.git")
        cli("check", "--locked", "--offline", scope=offline, error=b"modified checkout")
        git(checkout / "sub/inner", "remote", "set-url", "origin", base + "leaf.git")

    changed_origin()
    # Git may relocate submodule metadata without changing the pinned tree.
    git(checkout / "sub", "submodule", "absorbgitdirs")
    assert (checkout / "sub/inner/.git").is_file()
    cli("check", "--locked", "--offline", scope=offline)
    git(checkout, "submodule", "absorbgitdirs")
    assert all((checkout / path / ".git").is_file() for path in ("sub", "sub/inner"))
    cli("check", "--locked", "--offline", scope=offline)
    changed_origin()
    assert not visits
    print("Recursive: two explicit mappings, relative URL, pinned gitlinks, vendor and changed origin passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit mirror fetch ") as tmp:
        work = Path(tmp).resolve()
        with fixture(work) as server:
            check(args.exe.resolve(strict=True), work, server)
