"""Check a mixed Sunbit dependency graph against local Git repositories."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": "file"}
    env.pop("SUNBIT_CACHE_DIR", None)

    def run(command, cwd, ok=True):
        proc = subprocess.run(command, cwd=cwd, env=env, capture_output=True, timeout=90)
        assert (proc.returncode == 0) == ok, (command, proc.returncode, proc.stdout, proc.stderr)
        return proc

    repo = work / "git source"
    repo.mkdir()

    def git(*args):
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   repo).stdout.decode().strip()

    def commit(value):
        (repo / "leaf.goose").write_text(f"namespace leaf;\nfn value() -> i64 {{ return {value}; }}\n",
                                         encoding="utf-8")
        git("add", "leaf.goose")
        git("commit", "-qm", str(value))
        return git("rev-parse", "HEAD")

    git("init", "-q", "--object-format=sha1")
    a = commit(1)
    git("tag", "-am", "first", "v1")
    git("tag", "alias")
    url = repo.as_uri()
    project = work / "consumer"
    lib = project / "local"
    lib.mkdir(parents=True)
    (project / "main.goose").write_text("import mid;\nfn main() { print(mid::value()); }\n",
                                       encoding="utf-8")
    (lib / "mid.goose").write_text(f'namespace mid;\nimport leaf from "{url}@alias";\n'
                                   'fn value() -> i64 { return leaf::value(); }\n', encoding="utf-8")
    manifest = project / "bit.project"
    manifest.write_text('format = 1; name = "consumer"; entry = "main.goose";\n'
                        f'git = [["leaf", "{url}", "v1"]];\n'
                        'paths = [["mid", "local"], ["unused", "absent"]];\n', encoding="utf-8")
    lock = project / "bit.lock"
    run([bit, "lock", "--project", manifest], work)
    original = lock.read_bytes()
    assert original.endswith(b"\n") and b"\r" not in original
    expected = {"format": 1, "project": {"name": "consumer", "entry": "main.goose"},
                "roots": ["mid"], "packages": [
                    {"name": "leaf", "kind": "git", "url": url, "ref": "v1", "objectFormat": "sha1",
                     "commit": a, "requires": []},
                    {"name": "mid", "kind": "path", "path": "local",
                     "requires": [{"name": "leaf", "url": url, "ref": "alias"}]}]}
    assert json.loads(original) == expected, original
    inline = work / "inline consumer"
    (inline / "tests").mkdir(parents=True)
    (inline / "bit.project").write_text('format = 1; name = "inline"; entry = "main.goose";\n')
    (inline / "main.goose").write_text(f'import leaf from "{url}@v1";\nfn main() {{ print(leaf::value()); }}\n')
    (inline / "tests" / "pin_test.goose").write_text('import leaf;\nfn main() { assert(leaf::value() == 1); }\n')
    run([bit, "lock"], inline)
    pinned = (inline / "bit.lock").read_bytes()
    b = commit(2)
    git("tag", "-f", "v1", b)
    git("tag", "-f", "alias", b)
    for backend in ("--jit", "--native"):
        assert run([bit, "test", backend, "--offline"], inline).stdout.splitlines()[-1] == b"1 passed, 0 failed"
    assert (inline / "bit.lock").read_bytes() == pinned
    run([bit, "lock", "--offline"], project)
    run([bit, "lock"], project)
    assert lock.read_bytes() == original
    # Two independent consumers can still fetch the old commit after the
    # remote ref moved. Their native executables must actually run A.
    for i in (1, 2):
        env["SUNBIT_HOME"] = str(work / f"cold cache {i}")
        missing = run([bit, "fetch", "--offline"], project, ok=False)
        assert all(s in missing.stderr for s in (b"leaf", url.encode(), a.encode(), b"bit fetch")), missing
        if i == 1:
            run([bit, "fetch", "--project", manifest], work)
        args = [bit, "build", "--locked"]
        if i == 1:
            args.append("--offline")
        exe = work / f"rebuilt-{i}{'.exe' if os.name == 'nt' else ''}"
        run([*args, "-o", exe], project)
        assert run([exe], work).stdout == b"1\n"
        assert run([bit, "run", "--offline"], project).stdout == b"1\n"
        assert lock.read_bytes() == original
    old_manifest = manifest.read_text(encoding="utf-8")
    manifest.write_text(old_manifest.replace('"absent"', '"moved-but-unused"'), encoding="utf-8")
    run([bit, "check", "--locked", "--offline"], project)
    assert lock.read_bytes() == original
    manifest.write_text(old_manifest.replace('"v1"', '"alias"'), encoding="utf-8")
    changed = run([bit, "fetch", "--offline"], project, ok=False)
    assert b"stale" in changed.stderr and b"leaf" in changed.stderr and lock.read_bytes() == original
    manifest.write_text(old_manifest, encoding="utf-8")
    # A malformed or conflicting old lock must survive the failed command.
    for bad in (original.replace(b'"format": 1', b'"format": 1, "format": 1'),
                original.replace(b'"roots": ["mid"]', b'"roots": ["missing"]'),
                original.replace(a.encode(), b"short")):
        lock.write_bytes(bad)
        assert bad != original
        run([bit, "lock"], project, ok=False)
        assert lock.read_bytes() == bad
    lock.write_bytes(original)
    previous = (lib / "mid.goose").read_text(encoding="utf-8")
    (lib / "mid.goose").write_text(previous.replace("@alias", "@newtag"), encoding="utf-8")
    git("tag", "newtag", b)
    mismatch = run([bit, "lock"], project, ok=False)
    assert b"conflicting commits" in mismatch.stderr and lock.read_bytes() == original, mismatch
    (lib / "mid.goose").write_text(previous, encoding="utf-8")
    for args in (["--update"], ["--update", "mid"], ["--update", "absent"], ["--offline", "--update", "leaf"]):
        run([bit, "lock", *args], project, ok=False)
        assert lock.read_bytes() == original
    run([bit, "lock", "--update", "leaf"], project)
    updated = json.loads(lock.read_bytes())
    expected["packages"][0]["commit"] = b
    assert updated == expected, updated
    assert run([bit, "run", "--locked", "--offline"], project).stdout == b"2\n"

    # A new mid version drops olddep and requests the B commit of leaf.
    # Moving an unrelated tag at the same time must leave its lock untouched.
    def package(name, body):
        directory = work / ("repo-" + name)
        directory.mkdir()
        run(["git", "init", "-q"], directory)
        publish(directory, name, body)
        return directory

    def publish(directory, name, body):
        (directory / f"{name}.goose").write_text(f"namespace {name};\n" + body, encoding="utf-8")
        run(["git", "add", "."], directory)
        run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "revision"],
            directory)
        run(["git", "tag", "-f", "stable"], directory)

    olddep = package("olddep", "fn n() -> i64 { return 5; }\n")
    spare = package("spare", "fn n() -> i64 { return 7; }\n")
    mid = package("mid", "import olddep;\nfn value() -> i64 { return olddep::n(); }\n")
    git("tag", "-f", "v1", a)
    manifest.write_text('format = 1; name = "consumer"; entry = "main.goose";\n' +
                        'git = ' + json.dumps([["mid", mid.as_uri(), "stable"], ["spare", spare.as_uri(), "stable"],
                                              ["olddep", olddep.as_uri(), "stable"], ["leaf", url, "v1"]]) +
                        ';\n', encoding="utf-8")
    (project / "main.goose").write_text("import mid;\nimport leaf;\nimport spare;\n"
                                       "fn main() { print(mid::value() + leaf::value() + spare::n()); }\n",
                                       encoding="utf-8")
    run([bit, "lock", "--update", "mid", "--update", "leaf"], project)
    before = lock.read_bytes()
    spare_locked = next(p for p in json.loads(before)["packages"] if p["name"] == "spare")
    assert run([bit, "run", "--offline"], project).stdout == b"13\n"
    git("tag", "-f", "v1", b)
    publish(spare, "spare", "fn n() -> i64 { return 100; }\n")
    publish(mid, "mid", f'import leaf from "{url}@newtag";\nfn value() -> i64 {{ return leaf::value(); }}\n')
    conflict = run([bit, "lock", "--update", "mid"], project, ok=False)
    assert b"--update leaf" in conflict.stderr and lock.read_bytes() == before, conflict
    run([bit, "lock", "--update", "mid", "--update", "leaf"], project)
    nodes = {p["name"]: p for p in json.loads(lock.read_bytes())["packages"]}
    assert set(nodes) == {"mid", "leaf", "spare"} and nodes["spare"] == spare_locked, nodes
    assert nodes["mid"]["requires"] == [{"name": "leaf", "url": url, "ref": "newtag"}]
    assert run([bit, "run", "--locked", "--offline"], project).stdout == b"11\n"

    # A full SHA-256 commit can be locked directly. It must not share the
    # abbreviated-commit cache or be interpreted as a branch name.
    repo = work / "sha256 source"
    repo.mkdir()
    git("init", "-q", "--object-format=sha256")
    sha256 = commit(3)
    manifest.write_text('format = 1; name = "consumer"; entry = "main.goose";\n'
                        f'git = [["leaf", "{repo.as_uri()}", "{sha256}"]];\n', encoding="utf-8")
    (project / "main.goose").write_text("import leaf;\nfn main() {}\n", encoding="utf-8")
    run([bit, "lock"], project)
    node, = json.loads(lock.read_bytes())["packages"]
    assert node["objectFormat"] == "sha256" and node["commit"] == sha256 and len(sha256) == 64, node
    snapshot = lock.read_bytes()
    invalid = json.loads(snapshot)
    invalid["packages"][0]["commit"] = "1" * 64
    lock.write_text(json.dumps(invalid), encoding="utf-8")
    result = run([bit, "lock"], project, ok=False)
    assert b"differs from the requested object" in result.stderr, result
    lock.write_bytes(snapshot)

    (project / "main.goose").write_text("fn main() {}\n", encoding="utf-8")
    stale = run([bit, "check"], project, ok=False)
    assert b"stale" in stale.stderr and lock.read_bytes() == snapshot, stale
    run([bit, "lock", "--offline"], project)
    empty = json.loads(lock.read_bytes())
    assert empty["roots"] == [] and empty["packages"] == [], empty


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project dependency lock checks passed")
