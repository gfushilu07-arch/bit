"""Exercise bit add/remove, the shared resolver, LSP and two-file recovery."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, uri_of
from packidx_cli import run
from project_transactions import open_snapshot


def definition(bit, app, env, doc, expected, *, entry="main.goose"):
    with patch.dict(os.environ, env):
        client = Client(bit, app)
    try:
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(app), "name": "consumer"}],
                       "initializationOptions": {"entryFiles": [str(app / entry)]}})
        client.send("initialized", {}, request=False)
        uri, text = uri_of(doc), doc.read_text()
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1, "text": text}}, request=False)
        line, call = next((i, s) for i, s in enumerate(text.splitlines()) if "::answer" in s)
        loc = client.request("textDocument/definition", {"textDocument": {"uri": uri},
                             "position": {"line": line, "character": call.index("::answer") + 2}})
        assert loc and loc["uri"] == uri_of(expected), (loc, client.published)
        assert not client.published[uri.lower()], client.published
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
        return loc["range"]["start"]
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def check(bit, work):
    home, cache = work / "home", work / "empty cache"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(SUNBIT_HOME=str(home), SUNBIT_CACHE_DIR=str(cache), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file")
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    app, other = work / "项目 app", work / "second"
    dep, bridge, index = work / "path lib", work / "bridge", work / "index"
    for d in (app, other, app / "tests", dep, bridge, index):
        d.mkdir()
    module = dep / "dep.goose"
    module.write_text("namespace dep;\nfn answer() -> i64 { return 42; }\n")
    manifest, lock = app / "bit.project", app / "bit.lock"
    entry, test = app / "main.goose", app / "tests/answer_test.goose"
    header = 'format = 1; name = "example"; entry = "main.goose";\n'
    empty = "fn main() {}\n"
    use = "import dep;\nfn main() { print(dep::answer()); }\n"
    original = b'\xef\xbb\xbf' + (header + '// preserve me\npaths = [\n    ["other", // keep inside\n'
                                      '     "../missing"] // after row\n];\n').replace("\n", "\r\n").encode()
    manifest.write_bytes(original)
    entry.write_text(empty)

    def command(*args, cwd=app, settings=env, code=0):
        return run([bit, *args], cwd=cwd, env=settings, code=code)

    def pair(folder=app):
        return tuple(p.read_bytes() if p.exists() else None for p in (folder / "bit.project", folder / "bit.lock"))

    def reject(*args, cwd=app, settings=env):
        before = pair(cwd)
        res = command(*args, cwd=cwd, code=1, settings=settings)
        assert res.stderr and before == pair(cwd), res
        assert not (cwd / ".bit.edit.pending").exists()
        return res.stderr

    for verb in ("add", "remove"):
        assert ("bit " + verb).encode() in command("help", verb).stdout
    for shell in ("bash", "zsh", "fish", "powershell"):
        lines = command("completion", shell).stdout.splitlines()
        for verb, flag in ((b"add", b"registry"), (b"remove", b"offline"), (b"lock", b"recover")):
            assert any(verb in line and flag in line for line in lines), (shell, verb, flag)
    for bad in ([], ["dep"], ["dep", "--path", "here", "--git", "a/b"], ["dep", "--path", "a", "--path", "b"],
                ["dep", "--path", "/absolute"], ["dep", "--git", "x/y", "--rev", "main"],
                ["dep", "--version", "1.4.0"], ["dep", "--registry", "missing", "--version", "1.4.0"],
                ["dep", "--registry", "bad", "--version", "1.4", "--index", index.as_uri()]):
        reject("add", *bad)
    assert b"unknown package" in reject("remove", "dep")
    assert pair() == (original, None)
    manifest.write_bytes(original + b'git = [["temp", /* inline */ "owner/repo", "v1"]];\r\n')
    command("remove", "temp", "--offline")
    assert b"/* inline */" in manifest.read_bytes()
    manifest.write_bytes(original)
    lock.unlink()
    local = ["add", "dep", "--path", "../path lib", "--offline"]
    msg = command(*local, "--project", manifest.relative_to(work), cwd=work, settings=offline)
    assert b"not reachable" in msg.stdout and not json.loads(lock.read_bytes())["packages"], msg
    assert manifest.read_bytes() == original.replace(b'] // after row', b'], // after row').replace(
        b'\r\n];', b'\r\n    ["dep", "../path lib"]\r\n];')
    assert b"already declared" in reject(*local)
    command("remove", "other")
    assert b"// keep inside" in manifest.read_bytes() and b"// after row" in manifest.read_bytes()
    entry.write_text(use)
    assert b"main.goose:1" in reject("remove", "dep")
    command("lock", "--offline")
    assert command("run", "--locked", "--offline", settings=offline).stdout.strip() == b"42"
    definition(bit, app, offline, entry, module)
    (bridge / "bridge.goose").write_text("import dep;\nnamespace bridge;\nfn answer() -> i64 { return dep::answer(); }\n")
    entry.write_text(use.replace("dep", "bridge"))
    command("add", "bridge", "--path", "../bridge")
    why = reject("remove", "dep")
    assert b"bridge.goose:1" in why and b"project -> bridge -> dep" in why, why
    assert entry.read_text() == use.replace("dep", "bridge")
    entry.write_text(empty)
    command("remove", "bridge")
    command("remove", "dep")
    print("Path declarations, preserved comments, direct and transitive imports passed", flush=True)

    test.write_text(use)
    entry.write_text(use)
    assert b"test-only" in reject(*local, "--test")
    entry.write_text(empty)
    command(*local, "--test")
    graph = json.loads(lock.read_bytes())
    assert graph["format"] == 3 and graph["testPackages"] == ["dep"] and graph["application"]["packages"] == []
    assert graph["tests"]["roots"] == ["dep"] and b"format = 3" in manifest.read_bytes()
    assert b"1 passed, 0 failed" in command("test", "--locked", "--offline", settings=offline).stdout
    definition(bit, app, offline, test, module)
    assert b"answer_test.goose:1" in reject("remove", "dep")
    test.write_text("import .helper;\nfn main() {}\n")
    (test.parent / "helper.goose").write_text("import dep;\n")
    assert b"helper.goose:1" in reject("remove", "dep")
    test.write_text(empty)
    granted = pair()
    command("remove", "dep", "--offline")
    assert b'"dep"' not in manifest.read_bytes() and json.loads(lock.read_bytes())["format"] == 1
    assert test.read_text() == empty
    removed = pair()
    print("Test isolation, live test imports and offline CLI/LSP agreement passed", flush=True)

    # Restore each on-disk boundary of a real removal. Recovery is a local
    # metadata operation and does not require a valid application entry.
    journal = app / ".bit.edit.pending"
    def interrupted(start, finish):
        fields = (b"sunbit-edit-v1", b"bit.project", start[0], finish[0], start[1] or b"", finish[1])
        journal.write_bytes(b"\0".join(fields) + b"\0")
    for start, current, expected in ((granted, granted, granted), (granted, (granted[0], removed[1]), granted),
                                     (granted, removed, removed), ((granted[0], None), (granted[0], removed[1]),
                                                                  (granted[0], None))):
        manifest.write_bytes(current[0])
        lock.write_bytes(current[1])
        interrupted(start, removed)
        assert b"--recover" in command("check", "--locked", "--offline", code=1).stderr
        command("lock", "--recover", "--offline", settings=offline)
        assert pair() == expected and not journal.exists(), pair()
    manifest.write_bytes(granted[0])
    lock.write_bytes(removed[1] + b"\n")
    interrupted(granted, removed)
    changed = pair()
    assert b"independently changed" in command("lock", "--recover", code=1).stderr
    assert pair() == changed and journal.is_file()
    lock.write_bytes(removed[1])
    command("lock", "--recover")
    assert pair() == granted
    for malformed in (b"", b"sunbit-edit-v1\0bit.project", b"invalid\0" * 7):
        journal.write_bytes(malformed)
        command("lock", "--recover", code=1)
        assert pair() == granted and journal.read_bytes() == malformed
        journal.unlink()

    # Force the second replacement to fail after the lock was published.
    if os.name == "nt":
        with open_snapshot(manifest, share_delete=False):
            assert b"atomically write" in reject("remove", "dep")
            # Windows retries the blocked second rename. Terminate the
            # live writer after observing its new lock and recover on disk.
            proc = subprocess.Popen([bit, "remove", "dep", "--offline"], cwd=app, env=offline,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 30
                while proc.poll() is None and time.monotonic() < deadline:
                    with open_snapshot(lock) as reader:
                        if reader.read() == removed[1]:
                            break
                    time.sleep(0.01)
                assert proc.poll() is None and journal.is_file() and lock.read_bytes() == removed[1]
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.communicate(timeout=15)
        assert pair() == (granted[0], removed[1])
        command("lock", "--recover", settings=offline)
    else:
        long_name = app / ("a" * 244)
        long_name.write_bytes(granted[0])
        assert b"atomically write" in reject("remove", "dep", "--project", long_name)
        assert long_name.read_bytes() == granted[0]
    assert pair() == granted and not journal.exists()
    print("Failed second replacement, recovery boundaries and external lock edits passed", flush=True)

    def git(repo, *args):
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   cwd=repo, env=env).stdout.decode().strip()

    def commit(repo, message):
        git(repo, "add", "-f", ".")
        git(repo, "commit", "-qm", message)
        return git(repo, "rev-parse", "HEAD")

    for repo in (dep, index):
        git(repo, "init", "-q", "--object-format=sha1")
    first = commit(dep, "1.4.0")
    module.write_text(module.read_text().replace("42", "64"))
    latest = commit(dep, "1.6.0")
    (index / "registry.json").write_text('{"format":1}')
    records = index / "packages/dep"
    records.mkdir(parents=True)
    for version, oid in (("1.4.0", first), ("1.6.0", latest)):
        (records / (version + ".json")).write_text(json.dumps(
            dict(name="dep", version=version, url=dep.as_uri(), objectFormat="sha1", commit=oid)))
    commit(index, "releases")
    proj, source, locked = other / "bit.project", other / "main.goose", other / "bit.lock"
    proj.write_text(header.rstrip())
    source.write_text(use)
    fixed = ["add", "dep", "--git", dep.as_uri(), "--rev", first]
    reject(*fixed, "--offline", cwd=other, settings=offline)

    # Hold the project guard while a cold checkout completes. Its creation
    # proves the writer has already taken the input snapshots.
    for changed in (proj, locked, source):
        saved = changed.read_bytes() if changed.exists() else None
        isolated = work / ("cache-" + changed.name)
        with (other / ".bit.lock.guard").open("a+b") as guard:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(guard, fcntl.LOCK_EX)
            proc = subprocess.Popen([bit, *fixed], cwd=other, env=dict(env, SUNBIT_CACHE_DIR=str(isolated)),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            limit = time.monotonic() + 60
            while proc.poll() is None and time.monotonic() < limit:
                if list(isolated.glob(f"pkg/locked/*/*/sha1/{first}/dep.goose")):
                    break
                time.sleep(0.02)
            else:
                proc.kill()
                raise AssertionError(proc.communicate(timeout=10))
            changed.write_bytes((saved or b"") + b"\n")
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 1 and b"changed" in err, (out, err)
        assert changed.read_bytes() == (saved or b"") + b"\n"
        if saved is None:
            changed.unlink()
        else:
            changed.write_bytes(saved)
        assert not locked.exists() and not (other / ".bit.edit.pending").exists()
    command(*fixed, cwd=other)
    checkout, = cache.glob(f"pkg/locked/*/*/sha1/{first}")
    assert first.encode() in proj.read_bytes() and first.encode() in locked.read_bytes()
    definition(bit, other, offline, source, checkout / "dep.goose")
    assert command("run", "--locked", "--offline", cwd=other, settings=offline).stdout.strip() == b"42"
    assert pair() == granted
    source.write_text(empty)
    command("remove", "dep", "--offline", cwd=other, settings=offline)
    assert first.encode() not in locked.read_bytes()
    print("Concurrent manifest, lock and source changes, pinned Git and two independent projects passed", flush=True)

    source.write_text(use)
    release = ["add", "dep", "--registry", "team"]
    alias = ["--index", index.as_uri()]
    reject(*release, *alias, "--version", "^2.0.0", cwd=other)
    for requirement, oid in (("1.4.0", first), ("~1.4.0", first), ("^1.4.0", latest)):
        command(*release, *alias, "--version", requirement, cwd=other)
        assert oid.encode() in locked.read_bytes()
        assert proj.read_text().count(index.as_uri()) == 1 and f'"{requirement}"' in proj.read_text()
        assert ("format = 2" if requirement == "1.4.0" else "format = 3") in proj.read_text()
        before = pair(other)
        if requirement == "1.4.0":
            cold = dict(env, SUNBIT_CACHE_DIR=str(work / "rebuild"))
            command("check", "--locked", "--offline", cwd=other, code=1, settings=cold)
            command("fetch", "--locked", cwd=other, settings=cold)
            output = other / ("consumer.exe" if os.name == "nt" else "consumer")
            command("build", "--locked", "--offline", "-o", output, cwd=other,
                    settings=dict(cold, GIT_ALLOW_PROTOCOL=""))
            assert run([output], cwd=other, env=offline).stdout.strip() == b"42" and pair(other) == before
        source.write_text(empty)
        command("remove", "dep", "--offline", cwd=other, settings=offline)
        assert 'releases = []' in proj.read_text()
        source.write_text(use)
        reject(*release, "--index", dep.as_uri(), "--version", "1.4.0", cwd=other)
        alias = []
    assert pair() == granted
    print("Exact versions, explicit ranges, index reuse and cold offline rebuild passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project add/remove checks passed")
