"""Resolve two independent applications through a local Git release index."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "test"), str(REPO / "scripts")]
from setup_pack_projects import VERSION, setup
from check_registry import RESERVED


def check(bit, work):
    lexer = (REPO / "src/lexer.h").read_text(encoding="utf-8")
    keywords = lexer.split("#define TOKENS_KEYWORDS", 1)[1].split("\n\n", 1)[0]
    assert set(re.findall(r'"([a-z0-9_]+)"', keywords)) == RESERVED
    projects = work / "team projects"
    source_oid = setup(bit, projects, registry=True)
    index, library = projects / "index", projects / "packindex"
    env = {**os.environ, "GIT_ALLOW_PROTOCOL": "file", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    env.pop("SUNBIT_CACHE_DIR", None)
    def git(cwd, *args):
        return subprocess.check_output(["git", "-c", "user.name=Team", "-c", "user.email=team@example.org",
                                        *args], cwd=cwd, env=env).decode().strip()
    def run(project, *args, error=None, offline=False):
        cache = projects / "caches" / project.name
        settings = dict(env, SUNBIT_HOME=str(projects / "homes" / project.name),
                        SUNBIT_CACHE_DIR=str(cache), GIT_ALLOW_PROTOCOL="" if offline else "file")
        r = subprocess.run([bit, *args], cwd=project, env=settings, capture_output=True, timeout=90)
        assert (r.returncode == 0 if error is None else r.returncode == 1 and error in r.stderr), (args, r)
        return r

    root = projects / "packstat"
    index_oid = git(index, "rev-parse", "HEAD")
    for name in ("packstat", "packwhere"):
        project = projects / name
        lock = project / "bit.lock"
        snapshot = lock.read_bytes()
        data = json.loads(snapshot)
        assert data["format"] == 2 and data["roots"] == ["packindex"]
        assert data["packages"] == [dict(name="packindex", kind="release", registry=index.as_uri(),
                                          indexCommit=index_oid, version=VERSION, url=library.as_uri(),
                                          commit=source_oid, objectFormat="sha1", requires=[])]
        run(project, "lock", "--offline", offline=True)
        assert lock.read_bytes() == snapshot
        run(project, "check", "--locked", "--offline", offline=True)
        binary = work / (name + (".exe" if os.name == "nt" else ""))
        run(project, "build", "--locked", "--offline", "-o", binary, offline=True)
        assert subprocess.check_output([binary, "--help"]).startswith(f"usage: {name} ".encode())

    manifest, lock, entry = root / "bit.project", root / "bit.lock", root / "main.goose"
    config, original, code = manifest.read_text(), lock.read_bytes(), entry.read_text()
    for old, new, message in [('["packindex", "team"', '["Packindex", "team"', b"lowercase"),
                              ('"team", "1.0.0"', '"other", "1.0.0"', b"unknown registry alias"),
                              ('"1.0.0"', '"1.00.0"', b"exact three-part"),
                              ('"1.0.0"', '"^1.0.0"', b"exact three-part"),
                              ('"1.0.0"', '"1.0.1"', b"missing registry entry"),
                              (index.as_uri(), "https://token@example.invalid/i", b"embedded credentials"),
                              ("format = 2", "format = 1", b"registries")]:
        manifest.write_text(config.replace(old, new), encoding="utf-8")
        run(root, "lock", error=message)
        assert lock.read_bytes() == original
    manifest.write_text(config, encoding="utf-8")

    # A source-file requirement may specify another ref at the same source commit.
    entry.write_text(code.replace("import packindex;", f'import packindex from "{library.as_uri()}@{VERSION}";'),
                     encoding="utf-8")
    run(root, "lock")
    assert json.loads(lock.read_bytes())["roots"][0]["ref"] == VERSION
    run(root, "check", "--offline", offline=True)
    entry.write_text(code.replace("import packindex;", 'import packindex from "example.invalid/team/other@v1";'),
                     encoding="utf-8")
    run(root, "lock", error=b"conflicts with")
    entry.write_text(code, encoding="utf-8")
    run(root, "lock")
    assert lock.read_bytes() == original

    # Moving the library's tag cannot alter a release in the index.
    git(library, "commit", "--allow-empty", "-qm", "another commit")
    git(library, "tag", "-f", VERSION)
    assert git(library, "rev-parse", "HEAD") != source_oid
    run(root, "lock", "--update", "packindex")
    assert lock.read_bytes() == original
    # Metadata verification should use one Git reader per snapshot even
    # when an index grows. Count top-level calls, not Git's subprocesses.
    trace = work / "review.jsonl"
    def inspect_index():
        trace.write_bytes(b"")
        subprocess.run([sys.executable, "-I", REPO / "scripts/check_registry.py", "--repo", index],
                       env=dict(env, GIT_TRACE2_EVENT=trace.as_posix()), check=True, capture_output=True, timeout=30)
        events = map(json.loads, trace.read_bytes().splitlines())
        calls = [e["argv"] for e in events if e["event"] == "start" and "/" not in e["sid"]]
        assert sum("--batch" in c for c in calls) == 1
        return len(calls)

    initial_calls = inspect_index()
    header = index / "registry.json"
    saved_header = header.read_bytes()
    header.write_bytes(b'{"format": 1.00000000000000001}\n')
    git(index, "commit", "-qam", "noninteger index format")
    run(root, "lock", "--update", "packindex", error=b"unsupported registry index format")
    assert lock.read_bytes() == original
    header.write_bytes(saved_header)
    git(index, "commit", "-qam", "restore index format")
    record = index / "packages/packindex/1.0.0.json"
    body = record.read_text(encoding="utf-8")
    for contents, message in [(body.replace('"name":', '"name":"extra","name":'), b"duplicate"),
                              (body.replace('"sha1"', '"sha256"'), b"invalid release identity"),
                              (body.replace(source_oid, git(library, "rev-parse", "HEAD")), b"immutable release")]:
        record.write_text(contents, encoding="utf-8")
        git(index, "commit", "-qam", "test record")
        run(root, "lock", "--update", "packindex", error=message)
        assert lock.read_bytes() == original
    record.write_text(body, encoding="utf-8")
    git(index, "commit", "-qam", "restore record")
    def review(base, expected=None):
        r = subprocess.run([sys.executable, "-I", index / "tools/check_registry.py", "--repo", index,
                            "--base", base, "--head", "HEAD"], capture_output=True, env=env, timeout=30)
        assert (r.returncode == 0 if expected is None else r.returncode == 1 and expected in r.stderr), r
    record.write_text(json.dumps(json.loads(body), indent=2) + "\n", encoding="utf-8")
    git(index, "commit", "-qam", "reformat release")
    review(index_oid)
    record.unlink()
    git(index, "commit", "-qam", "remove release")
    review(index_oid, b"immutable release")
    git(index, "revert", "--no-edit", "HEAD")
    # A withdrawal affects a fresh choice or explicit update. Ordinary lock,
    # fetch and build keep using their previously acknowledged source commit.
    marker = index / "yanked/packindex/1.0.0.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps(dict(name="packindex", version=VERSION)) + "\n", encoding="utf-8")
    git(index, "add", "yanked")
    git(index, "commit", "-qm", "withdraw release")
    withdrawn = git(index, "rev-parse", "HEAD")
    review(index_oid)
    run(root, "lock", "--update", "packindex", error=b"withdrawn")
    assert lock.read_bytes() == original
    run(root, "lock")
    assert lock.read_bytes() == original
    fresh = projects / "new-client"
    fresh.mkdir()
    (fresh / "bit.project").write_text(config, encoding="utf-8")
    (fresh / "main.goose").write_text(code, encoding="utf-8")
    run(fresh, "lock", error=b"withdrawn")
    assert not (fresh / "bit.lock").exists()
    for path, replacement, message in (
        (record, body.replace(source_oid, git(library, "rev-parse", "HEAD")), b"immutable release"),
        (record, None, b"withdrawal has no release"),
        (marker, None, b"withdrawal removed"),
        (marker, '{"name":"foo","version":"1.0.0"}', b"differs from path"),
    ):
        if replacement is None:
            path.unlink()
        else:
            path.write_text(replacement, encoding="utf-8")
        git(index, "commit", "-qam", "review candidate")
        review(withdrawn, message)
        git(index, "revert", "--no-edit", "HEAD")
    # Another version remains selectable, including a SHA-256 source object.
    second = projects / "sha256-source"
    second.mkdir()
    git(second, "init", "-q", "--object-format=sha256")
    shutil.copyfile(library / "packindex.goose", second / "packindex.goose")
    git(second, "add", "packindex.goose")
    git(second, "commit", "-qm", "release 1.0.1")
    next_oid = git(second, "rev-parse", "HEAD")
    next_record = dict(name="packindex", version="1.0.1", url=second.as_uri(), objectFormat="sha256", commit=next_oid)
    (record.parent / "1.0.1.json").write_text(json.dumps(next_record) + "\n", encoding="utf-8")
    git(index, "add", "packages")
    git(index, "commit", "-qm", "publish next version")
    review(withdrawn)
    (fresh / "bit.project").write_text(config.replace(VERSION, "1.0.1"), encoding="utf-8")
    run(fresh, "lock")
    chosen, = json.loads((fresh / "bit.lock").read_bytes())["packages"]
    assert (chosen["version"], chosen["objectFormat"], chosen["commit"]) == ("1.0.1", "sha256", next_oid)
    def add_versions(versions):
        for version in versions:
            (record.parent / (version + ".json")).write_text(json.dumps({**next_record, "version": version}) + "\n")
        git(index, "add", "packages")
        git(index, "commit", "-qm", "publish compatible and incompatible releases")

    def requirement(version):
        (fresh / "bit.project").write_text(config.replace("format = 2", "format = 3").replace(VERSION, version))

    def selected():
        return json.loads((fresh / "bit.lock").read_bytes())["packages"][0]["version"]

    large = "18446744073709551616"
    add_versions(["0.0.4", "0.0.5", "0.1.2", "0.1.10", "0.2.0", "1.1.9", "1.1.10", "1.10.0",
                  "2.0.0", f"{large}.0.2", f"{large}.0.10"])
    for req, expected in [(f"^{large}.0.0", f"{large}.0.10"), ("^0.0.4", "0.0.4"), ("^0.1.0", "0.1.10"), ("~1.1.0", "1.1.10"),
                          ("^1.0.0", "1.10.0")]:
        requirement(req)
        run(fresh, "lock", "--update", "packindex")
        assert selected() == expected
    pinned = (fresh / "bit.lock").read_bytes()
    withdrawn_versions = [f"1.30.{i}" for i in range(12)]
    add_versions(["1.20.0", *withdrawn_versions])
    for version in withdrawn_versions:
        (marker.parent / (version + ".json")).write_text(json.dumps(dict(name="packindex", version=version)))
    git(index, "add", "yanked")
    git(index, "commit", "-qm", "withdraw the newest matches")
    assert inspect_index() == initial_calls
    run(fresh, "lock", "--offline", offline=True)
    assert (fresh / "bit.lock").read_bytes() == pinned
    run(fresh, "lock", "--update", "packindex")
    assert selected() == "1.20.0"
    last_good = (fresh / "bit.lock").read_bytes()
    requirement("~9.0.0")
    run(fresh, "lock", error=b"no active release of packindex satisfies ~9.0.0")
    assert (fresh / "bit.lock").read_bytes() == last_good
    requirement("^1.0.0")
    git(second, "commit", "--allow-empty", "-qm", "incompatible source requirement")
    wrong = git(second, "rev-parse", "HEAD")
    (fresh / "main.goose").write_text(code.replace("import packindex;", f'import packindex from "{second.as_uri()}@{wrong}";'))
    run(fresh, "lock", error=b"conflicting commits for packindex")
    assert (fresh / "bit.lock").read_bytes() == last_good
    scoped = projects / "test-only-release"
    scoped.mkdir()
    scoped_manifest = config.replace("format = 2", "format = 3").replace(VERSION, "~1.1.0")
    (scoped / "bit.project").write_text(scoped_manifest + '\ntest_packages = ["packindex"];\n')
    (scoped / "main.goose").write_text("fn main() {}\n")
    (scoped / "tests").mkdir()
    (scoped / "tests/index_test.goose").write_text("import packindex;\nfn main() {}\n")
    run(scoped, "lock", "--update", "packindex")
    scoped_bytes = (scoped / "bit.lock").read_bytes()
    scoped_graphs = json.loads(scoped_bytes)
    assert scoped_graphs["application"]["packages"] == [] and scoped_graphs["testPackages"] == ["packindex"]
    assert scoped_graphs["tests"]["packages"][0]["version"] == "1.1.10"
    scoped_entry = scoped / "main.goose"
    (scoped / "bit.project").write_text(scoped_manifest)
    scoped_entry.write_text("import packindex;\nfn main() {}\n")
    run(scoped, "lock", "--offline", offline=True)
    assert json.loads((scoped / "bit.lock").read_bytes())["packages"] == scoped_graphs["tests"]["packages"]
    (scoped / "bit.project").write_text(scoped_manifest + '\ntest_packages = ["packindex"];\n')
    scoped_entry.write_text("fn main() {}\n")
    run(scoped, "lock", "--offline", offline=True)
    assert (scoped / "bit.lock").read_bytes() == scoped_bytes
    # Updating only the production package must not silently change an existing
    # test dependency whose manifest requirement no longer fits its lock.
    selective = projects / "selective"
    selective.mkdir()
    (library / "appdep.goose").write_text("namespace appdep;\n")
    git(library, "add", "appdep.goose")
    git(library, "commit", "-qm", "add application dependency")
    (selective / "main.goose").write_text("import appdep;\nfn main() {}\n")
    selective_config = scoped_manifest + (f'\ngit = [["appdep", "{library.as_uri()}", "HEAD"]];\n'
                                           'test_packages = ["packindex"];\n')
    config_file = selective / "bit.project"
    config_file.write_text(selective_config)
    run(selective, "lock")
    saved = (selective / "bit.lock").read_bytes()
    config_file.write_text(selective_config.replace("~1.1.0", "~0.1.0"))
    run(selective, "lock", "--update", "appdep", error=b"include --update packindex")
    assert (selective / "bit.lock").read_bytes() == saved
    run(selective, "lock", "--update", "appdep", "--update", "packindex")
    assert json.loads((selective / "bit.lock").read_bytes())["tests"]["packages"][0]["version"] == "0.1.10"
    # Git can store case-colliding paths even on a case-insensitive working tree.
    blob = git(index, "rev-parse", "HEAD:packages/packindex/1.0.0.json")
    git(index, "update-index", "--add", "--cacheinfo", f"100644,{blob},packages/Packindex/1.0.0.json")
    git(index, "commit", "-qm", "case collision")
    review(withdrawn, b"registry directory")
    # Use a different case-sensitive Git index entry only; never check out the collision.
    git(index, "update-index", "--force-remove", "--", "packages/Packindex/1.0.0.json")
    git(index, "commit", "-qm", "clear collision")
    review(withdrawn)
    # A locked fetch into a new, empty cache needs only the source Git repository.
    index.rename(projects / "index unavailable")
    shutil.move(projects / "caches" / scoped.name, work / "previous test cache")
    run(scoped, "build", "--locked", "--offline", "-o", work / "production-only", offline=True)
    run(scoped, "fetch", "--locked")
    assert run(scoped, "test", "--locked", "--offline", offline=True).stdout.splitlines()[-1] == b"1 passed, 0 failed"
    assert (scoped / "bit.lock").read_bytes() == scoped_bytes
    shutil.move(projects / "caches" / root.name, work / "original cache")
    run(root, "fetch", "--locked")
    library.rename(projects / "source unavailable")
    for name in ("packstat", "packwhere"):
        run(projects / name, "build", "--locked", "--offline", "-o", work / (name + "-withdrawn"), offline=True)
    assert lock.read_bytes() == original

    tests = root / "tests"
    tests.mkdir()
    (tests / "release_test.goose").write_text(
        'import packindex;\nfn main() { let index, ok = packindex::open("", 20); assert(!ok); }\n')
    result = run(root, "test", "--locked", "--offline", offline=True)
    assert result.stdout.splitlines() == [b"ok tests/release_test.goose", b"1 passed, 0 failed"], result
    assert lock.read_bytes() == original

    # LSP opens the exact source in the CLI's populated cache with both
    # upstream repositories unavailable and every Git transport disabled.
    from lsp_protocol import Client, uri_of
    with patch.dict(os.environ, SUNBIT_HOME=str(projects / "homes" / root.name),
                    SUNBIT_CACHE_DIR=str(projects / "caches" / root.name), GIT_ALLOW_PROTOCOL=""):
        client = Client(bit, work)
    try:
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(root), "name": root.name}]})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {"uri": uri_of(entry), "languageId": "goose",
                    "version": 1, "text": code}}, request=False)
        line, text = next((n, t) for n, t in enumerate(code.splitlines()) if "packindex::open" in t)
        location = client.request("textDocument/definition", {"textDocument": {"uri": uri_of(entry)},
                                  "position": {"line": line, "character": text.index("::open") + 2}})
        cached, = (projects / "caches" / root.name).glob(f"pkg/locked/*/*/sha1/{source_oid}/packindex.goose")
        assert location and location["uri"] == uri_of(cached), location
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    bit = parser.parse_args().exe.resolve()
    with TemporaryDirectory(prefix="sunbit-registry-") as tmp:
        check(bit, Path(tmp).resolve())
    print("Verified exact releases, withdrawals, index review, independent offline builds and editor definitions")
