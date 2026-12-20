"""Pin three independent projects to local Git commits, then take every source repository offline."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test"), str(ROOT / "scripts")]
from setup_sqlite_projects import environment, init, commit
from logstored_service import run
from lsp_protocol import Client, uri_of
from release_target import standalone_environment, check_release_target, RELEASE_TARGETS
from user_client import check_pair, concurrent
from user_service import check_replacement, exercise, replacement_probe
from user_sessions import check_sessions, make_probe
from user_contract import FLAGS

PROBE = r'''
import httpclient;
import net;
import os;
import std;
import task;
import time;

var wire: u8[>..] = [];
async fn send(port: u16) {
    async scope g until time::after_ms(5000) {
        match await net::connect(net::loopback(port)) {
            Opened peer => {
                defer net::close(take peer);
                match await net::write_all<u8[8192]>(peer, wire) {
                    Written => {},
                    _ => { abort("sending test input"); },
                }
                var data: u8[..8192] = [];
                loop {
                    match await net::read_some(peer) {
                        Data part => { data.append(part.bytes[..part.len]); },
                        Eof => { break; },
                        ReadError => { break; },
                    }
                }
                let reply = httpclient::decode(data);
                assert(reply.error == httpclient::Error.Ok);
                print(reply.status, " ", reply.body);
            },
            OpenError code => { abort("connection failed"); },
        }
    }
}
fn main() {
    let a = args();
    if a.len == 1 {
        let r = httpclient::make(httpclient::Method.Get, "http://127.0.0.1:1234/health");
        assert(httpclient::encode(r, false).len > 0);
        print("ok");
        return;
    }
    let port, valid = parse_uint(a[1]);
    assert(valid && port > 0 && port <= 65535);
    let n = read_file(a[2], 0, 8193, wire);
    assert(n > 0 && n <= 8192);
    match task::run(send(port as u16)) { Completed => {}, _ => { abort("wire test failed"); }, }
}
'''
MINIMAL = 'import httpclient;\nfn main() { assert(httpclient::make(httpclient::Method.Get, "http://localhost/").address.len > 0); }\n'
PACKAGES = {
    "userd": ("workpool", "httproute", "userapi", "url", "http1", "http1server", "userstore", "sqlite"),
    "userctl": ("userapi", "url", "http1", "httpclient"),
    "probe": ("url", "http1", "httpclient"),
}


def definition(bit, env, app, source, package, function, revision):
    body = source.read_text(encoding="utf-8")
    position = next((i, text.index("::" + function) + 2) for i, text in enumerate(body.splitlines())
                    if f"{package}::{function}(" in text)
    uri = uri_of(source)
    with patch.dict(os.environ, env, clear=True):
        client = Client(bit, app)
    try:
        client.request("initialize", {"capabilities": {}, "rootUri": uri_of(app)})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "goose",
                    "version": 1, "text": body}}, request=False)
        result = client.request("textDocument/definition", {"textDocument": {"uri": uri},
                                "position": {"line": position[0], "character": position[1]}})
        cached, = Path(env["SUNBIT_CACHE_DIR"]).glob(f"pkg/locked/*/*/sha1/{revision}/{package}.goose")
        assert result and result["uri"] == uri_of(cached) and not client.published.get(uri.lower()), (result, client.published)
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def libraries(examples, repos):
    repos.mkdir()
    pins = {}
    env = environment(repos / "home")
    for name in sorted(set().union(*PACKAGES.values())):
        repo = repos / name
        init(repo, env)
        src = examples / ("blobput/sqlite" if name == "sqlite" else name)
        files = [name + ".goose"] + (["sqlite.build"] if name == "sqlite" else [])
        for file in files:
            shutil.copyfile(src / file, repo / file)
        oid = commit(repo, env, name, *files)
        pins[name] = [name, repo.as_uri(), oid]
    return pins


def install(bit, root, examples, app, pins):
    name = app.name
    env = environment(root / (name + "-home"))
    env["SUNBIT_CACHE_DIR"] = str(root / (name + "-cache"))
    assert not Path(env["SUNBIT_CACHE_DIR"]).exists()
    init(app, env)
    if name == "probe":
        (app / "main.goose").write_text(PROBE)
        (app / "tests").mkdir()
        (app / "tests/wire_test.goose").write_text(MINIMAL)
    else:
        for path in (examples / name).glob("*.goose"):
            shutil.copyfile(path, app / path.name)
        shutil.copytree(examples / name / "tests", app / "tests")
    deps = [pins[dep] for dep in PACKAGES[name]]
    manifest = app / "bit.project"
    manifest.write_text(f'format = 1;\nname = "{name}";\nentry = "main.goose";\ngit = {json.dumps(deps)};\n')
    run([bit, "lock"], app, env)
    lock = app / "bit.lock"
    packages = json.loads(lock.read_bytes())["packages"]
    assert sorted([p["name"], p["url"], p["commit"]] for p in packages) == sorted(deps)
    assert all(p["kind"] == "git" for p in packages)
    commit(app, env, "Fix the initial graph", "bit.lock", "bit.project", "*.goose", "tests", ".gitignore")
    return dict(env, GIT_ALLOW_PROTOCOL="")


def rollback(bit, app, pins, env):
    # A real replacement revision has a different API. Check that the
    # pinned client rejects it, then restore the original manifest and lock.
    repo = app.parent / "authors/httpclient"
    online = dict(env, GIT_ALLOW_PROTOCOL="file")
    module = repo / "httpclient.goose"
    module.write_text("namespace httpclient;\nfn incompatible() {}\n")
    bad = commit(repo, online, "Remove the request API", module.name)
    manifest, lock = app / "bit.project", app / "bit.lock"
    original = manifest.read_bytes(), lock.read_bytes()
    manifest.write_bytes(original[0].replace(pins["httpclient"][2].encode(), bad.encode()))
    try:
        run([bit, "check", *FLAGS], app, env, code=1)
        assert lock.read_bytes() == original[1]
        run([bit, "lock", "--update", "httpclient"], app, online)
        assert bad.encode() in lock.read_bytes()
        failure = subprocess.run([bit, "check", *FLAGS], cwd=app, env=env, capture_output=True, timeout=90)
        assert failure.returncode == 1 and b"httpclient" in failure.stderr, failure
    finally:
        manifest.write_bytes(original[0])
        lock.write_bytes(original[1])
    run([bit, "check", *FLAGS], app, env)


def verify(bit, app, env, pins, target):
    src, package, symbol = {
        "userd": ("main.goose", "userstore", "init"),
        "userctl": ("userctl.goose", "httpclient", "request"),
        "probe": ("main.goose", "httpclient", "make"),
    }[app.name]
    run([bit, "check", *FLAGS], app, env)
    report = json.loads(run([bit, "doc", "--package", package, symbol, "--json", *FLAGS], app, env))
    assert report["package"] == package
    assert any(item["name"] == f"{package}::{symbol}" for item in report["items"]), report
    definition(bit, env, app, app / src, package, symbol, pins[package][2])
    tests = sorted(p.relative_to(app).as_posix() for p in (app / "tests").glob("*_test.goose"))
    assert tests and run([bit, "test", "--list", *FLAGS], app, env).decode().splitlines() == tests
    for path in tests:
        result = json.loads(run([bit, "test", "--jit", "--json", *FLAGS, path], app, env))
        assert result["passed"] == 1 and not result["failed"]
    result = json.loads(run([bit, "test", "--native", "--json", *FLAGS], app, env, building=True))
    assert result["passed"] == len(tests) and not result["failed"]
    program = app.parent / (app.name + "-bin" + bit.suffix)
    run([bit, "build", "-O2", *FLAGS, "-o", program], app, env, building=True)
    if target:
        check_release_target(program, target)
    if app.name == "probe":
        assert run([bit, "run", *FLAGS], app, env) == b"ok\n"
    print(app.name, "locked offline check, test, doc, LSP and build passed", flush=True)
    return program


def check(bit, examples, root, target=None):
    pins = libraries(examples, root / "authors")
    envs = {name: install(bit, root, examples, root / name, pins) for name in PACKAGES}
    saved = {root / name / f: (root / name / f).read_bytes() for name in PACKAGES for f in ("bit.project", "bit.lock")}
    rollback(bit, root / "userctl", pins, envs["userctl"])
    (root / "authors").rename(root / "offline")
    apps = {name: verify(bit, root / name, env, pins, target) for name, env in envs.items()}

    def native(name):
        return [apps[name]], standalone_environment()

    def jit(name):
        return [bit, "run", "--project", root / name / "bit.project", *FLAGS, "--"], envs[name]

    check_pair(native("userd"), native("userctl"), apps["probe"], root / "native")
    concurrent(native("userd"), native("userctl"), root)
    check_pair(jit("userd"), jit("userctl"), apps["probe"], root / "jit")
    check_replacement(bit, replacement_probe(root), envs["userd"], "-O2")
    check_sessions(bit, make_probe(root), envs["userd"], "-O2")
    exercise([apps["userd"]], root / "operations", standalone_environment())
    assert all(p.read_bytes() == data for p, data in saved.items())
    print("Git clients, rollback, locked queues, stop, restart and unchanged locks passed", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=ROOT / "examples")
    parser.add_argument("--target", choices=RELEASE_TARGETS)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="user-pkgs ") as tmp:
        check(args.exe.resolve(strict=True), args.examples.resolve(strict=True), Path(tmp).resolve(), args.target)
