"""Exercise signed main-only replication and recovery over isolated Git repositories."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from public_registry import restore
from registry_https import fixture

SCRIPTS = ROOT / "scripts"
MAIN = "refs/heads/main"


def exercise(bit, work, server, fmt):
    run, base = server.run, server.base
    local = dict(server.env, GIT_ALLOW_PROTOCOL="file")
    repo, origin, author = (work / name for name in ("writer", "github.git", "author.git"))
    copies = [work / name for name in ("gitee.git", "gitcode.git")]
    key = work / "publisher"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)

    def git(path, *args):
        return run("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                   "-c", "gpg.format=ssh", "-c", f"user.signingKey={key}", *args, cwd=path, scope=local)

    git(work, "clone", "-q", "--bare", "--no-local", work / "copy.git", author)
    for path in (repo, origin, *copies):
        git(work, "init", "-q", "--template=", "--object-format=" + fmt, "-b", "main",
            *(["--bare"] if path != repo else []), path)
    for copy in copies:
        hook = copy / "hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b"#!/bin/sh\necho read-only >&2\nexit 1\n")
        hook.chmod(0o755)

    def publish(message):
        git(repo, "add", ".")
        git(repo, "commit", "-qS", "-m", message)
        git(repo, "push", "-q", origin, MAIN)
        return git(repo, "rev-parse", MAIN)

    (repo / "registry.json").write_text('{"format":1}\n')
    (repo / "publishers").mkdir()
    for name in ("dep", "_registry"):
        (repo / f"publishers/{name}.allowed").write_text(
            'publisher namespaces="git" ' + key.with_suffix(".pub").read_text())
    root = publish("bootstrap")
    source = base + author.name
    release = dict(name="dep", version="1.4.0")
    record = repo / "packages/dep/1.4.0.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps(dict(release, url=source, objectFormat="sha1", commit=server.oid)))
    first = publish("release")
    # Leave unrelated data behind an extra ref. The export must select only main.
    other = git(origin, "hash-object", "-w", str(work / "copy.git/dep.goose"))
    git(origin, "update-ref", "refs/tags/excluded", other)
    now = int(time.time())
    primary = base + origin.name
    targets = [item for copy in copies for item in ("--replica", base + copy.name, copy)]
    prior, backup = work / "prior.json", work / "index.bundle"

    def checkpoint(head):
        return ["--root", root, "--head", head, "--confirmed-at", str(now), "--max-age", "3600"]

    def report(head, *args, states=("current", "current"), error=None):
        server.visits.clear()
        cmd = [sys.executable, "-I", SCRIPTS / "registry_replicas.py", "--index", origin,
               "--origin", primary, *checkpoint(head), *targets, *args]
        result = subprocess.run(cmd, env=server.env, capture_output=True, timeout=60)
        if error:
            assert result.returncode == 1 and error in result.stderr and not result.stdout, result
            return
        assert result.returncode == int(any(s != "current" for s in states)) and result.stdout, result
        doc = json.loads(result.stdout)
        assert doc["head"] == head and doc["sources"] == "not-checked" and not server.visits
        assert tuple(row["state"] for row in doc["replicas"]) == states, doc
        return doc

    def verify(path, head, *args, error=None):
        return run(sys.executable, "-I", SCRIPTS / "verify_registry_restore.py", "--index-only",
                   "--index", path, *checkpoint(head), *args, error=error)

    def cli(*args, cache="warm", **kwargs):
        env = dict(server.env, SUNBIT_CACHE_DIR=str(work / cache))
        if "--offline" in args or "--vendored" in args:
            env["GIT_ALLOW_PROTOCOL"] = ""
        return run(bit, *args, scope=env, **kwargs)

    before = cli("registry", "mirror", "list")
    assert report(first, states=("missing", "missing"))["mirrorCommand"] is None
    report(first, "--sync", "--confirmed-at", str(now - 7200), "--backup", backup, error=b"expired")
    assert not backup.exists() and all(not git(copy, "for-each-ref") for copy in copies)
    report(first, "--sync", "--replica", base + "bad.git", origin, error=b"distinct")
    # A recursive lookup would incorrectly accept HEAD -> alias -> main.
    git(origin, "symbolic-ref", "refs/heads/alias", MAIN)
    git(origin, "symbolic-ref", "HEAD", "refs/heads/alias")
    assert git(origin, "symbolic-ref", "HEAD") == MAIN
    report(first, "--sync", error=b"HEAD on main")
    git(origin, "symbolic-ref", "HEAD", MAIN)
    git(origin, "symbolic-ref", "--delete", "refs/heads/alias")
    git(copies[0], "symbolic-ref", "HEAD", "refs/heads/wrong")
    wrong = report(first, states=("unavailable", "missing"))
    assert "HEAD on main" in wrong["replicas"][0]["error"]
    git(copies[0], "symbolic-ref", "HEAD", MAIN)
    initial = report(first, "--sync")
    prior.write_text(json.dumps(initial))
    assert all(r["updated"] and r["lastConfirmedHead"] == first for r in initial["replicas"])
    assert cli("registry", "mirror", "list") == before
    cli(*initial["mirrorCommand"][1:])
    project, lock = work / "bit.project", work / "bit.lock"
    project.write_text('format=2; name="demo"; entry="main.goose";\n'
                       f'registries=[["team","{primary}"]]; releases=[["dep","team","1.4.0"]];\n')
    (work / "main.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
    server.visits.clear()
    cli("lock")
    assert set(server.visits) == {origin.name, copies[0].name, author.name}, server.visits
    saved = project.read_bytes(), lock.read_bytes()
    cli("vendor", "--locked", "--offline")
    # One replica unavailable, then both. Preserve prior observations but
    # omit unavailable sites from the proposed route. No client auto-import.
    for i, copy in enumerate(copies):
        copy.rename(copy.with_suffix(".down"))
        server.offline.add(copy.name)
        states = ("unavailable", "current" if not i else "unavailable")
        doc = report(first, "--previous", prior, states=states)
        assert doc["replicas"][0]["lastConfirmedAt"] == initial["replicas"][0]["lastConfirmedAt"]
        if not i:
            assert base + copy.name not in doc["mirrorCommand"]
            cli(*doc["mirrorCommand"][1:])
            server.visits.clear()
            cli("info", "dep", "--index", primary, cache="switch")
            assert set(server.visits) == {origin.name, copies[1].name}
        else:
            assert doc["mirrorCommand"] is None
            cli("info", "dep", "--index", primary, cache="both", error=b"cannot fetch confirmed index")
    for copy in copies:
        copy.with_suffix(".down").rename(copy)
    server.offline.clear()
    server.offline.add(origin.name)
    server.visits.clear()
    cli("lock", "--update", "dep", error=b"cannot confirm registry main")
    assert set(server.visits) == {origin.name}
    server.offline.clear()
    server.offline.add(author.name)
    marker = repo / "yanked/dep/1.4.0.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps(release))
    head = publish("withdrawal")
    lag = report(head, "--previous", prior, states=("behind", "behind"))
    for row in lag["replicas"]:
        assert row["head"] == first and row["missingWithdrawals"] == ["dep@1.4.0"]
        assert row["commitsBehind"] == 1 and row["lagSeconds"] >= 0 and row["lastConfirmedHead"] == first
    assert lag["mirrorCommand"] is None
    print("Lag", json.dumps(lag["replicas"][0], sort_keys=True))
    report(first, "--sync", "--backup", backup, error=b"recorded checkpoint")
    assert not backup.exists()
    verify(copies[0], head, error=b"recorded checkpoint")
    for copy in copies:
        run("git", "push", copy, MAIN, cwd=repo, scope=local, error=b"read-only")
    fork = git(copies[1], "commit-tree", "-S", "main^{tree}", "-p", first, "-m", "fork")
    git(copies[1], "update-ref", MAIN, fork, first)
    mixed = report(head, "--sync", "--backup", backup, states=("current", "diverged"))
    assert mixed["replicas"][0]["missingWithdrawals"] == []
    assert mixed["replicas"][1]["head"] == fork and git(copies[1], "rev-parse", MAIN) == fork
    verify(copies[1], head, error=b"recorded checkpoint")
    # Quarantine the wrong branch. A clean replacement must come from the primary.
    copies[1].rename(work / "quarantine.git")
    git(work, "init", "-q", "--bare", "--template=", "--object-format=" + fmt, "-b", "main", copies[1])
    final = report(head, "--sync", "--previous", prior)
    assert [r["updated"] for r in final["replicas"]] == [False, True]
    print("Replicas", json.dumps(final, sort_keys=True))
    recovered = work / "restored.git"
    with patch.dict(os.environ, local, clear=True):
        restore(backup, recovered, fmt)
    assert "sources NOT verified" in verify(recovered, head)
    original_backup = backup.read_bytes()
    result = subprocess.run([sys.executable, "-I", SCRIPTS / "registry_replicas.py", "--index", origin,
                             "--origin", primary, *checkpoint(head), *targets, "--backup", backup],
                            env=server.env, capture_output=True, timeout=60)
    assert result.returncode == 1 and not result.stdout and backup.read_bytes() == original_backup
    result = subprocess.run([sys.executable, "-I", SCRIPTS / "verify_registry_restore.py",
                             "--index-only", "--index", recovered, *checkpoint(head), "--source", source, author],
                            env=server.env, capture_output=True, timeout=60)
    assert result.returncode == 2 and b"cannot be combined" in result.stderr
    verify(recovered, head, "--confirmed-at", str(now - 7200), error=b"expired")
    verify(recovered, head, "--confirmed-at", str(now + 7200), error=b"future")
    verify(recovered, head, "--root", first, error=b"trusted root")
    run(sys.executable, "-I", SCRIPTS / "verify_registry_restore.py", "--index", recovered,
        "--root", root, "--head", head, error=b"no local mirror")
    expected = set(git(origin, "rev-list", "--objects", "--no-object-names", MAIN).splitlines())
    for path in (*copies, recovered):
        objects = set(git(path, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").splitlines())
        assert objects == expected and not objects.intersection((other, server.oid, git(path, "hash-object", key)))
        assert git(path, "for-each-ref", "--format=%(refname)") == MAIN
    # A valid main alone says nothing about stray refs or unrelated objects.
    git(recovered, "update-ref", "refs/tags/extra", first)
    verify(recovered, head, error=b"only a direct main")
    git(recovered, "update-ref", "-d", "refs/tags/extra", first)
    for path in (recovered, copies[0]):
        assert git(path, "hash-object", "-w", str(work / "copy.git/dep.goose")) == other
    verify(recovered, head, error=b"inventory differs")
    degraded = report(head, "--sync", states=("unavailable", "current"))
    assert "inventory differs" in degraded["replicas"][0]["error"]
    assert base + copies[0].name not in degraded["mirrorCommand"]
    assert not server.visits
    cli(*degraded["mirrorCommand"][1:])
    cli("lock", "--update", "dep", cache="after", error=b"was withdrawn")
    server.visits.clear()
    cli("fetch", "--locked", cache="empty", error=b"cannot fetch dep")
    assert set(server.visits) == {author.name}
    server.visits.clear()
    cli("registry", "mirror", "set", "--kind", "source", "--from", source, "--to", base + "copy.git")
    cli("fetch", "--locked", cache="optional")
    assert set(server.visits) == {"copy.git"}
    server.visits.clear()
    cli("run", "--locked", "--offline", cache="optional")
    cli("run", "--locked", "--offline")
    cli("check", "--vendored", cache="vendor-only")
    assert not server.visits and (project.read_bytes(), lock.read_bytes()) == saved
    print(fmt, "origin, user mirror, absent source, warm and vendor passed, no source objects in replicas or backup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    for fmt in ("sha1", "sha256"):
        with TemporaryDirectory(prefix="sunbit replica ") as td:
            work = Path(td).resolve()
            with fixture(work) as server:
                exercise(args.exe.resolve(strict=True), work, server, fmt)
