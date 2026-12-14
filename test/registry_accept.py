"""Exercise a public metadata-only writer against isolated Git HTTPS remotes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from public_registry import archive, install_receiver, restore
from registry_https import fixture

WRITER = ROOT / "scripts/accept_registry.py"


def exercise(bit, work, server, fmt):
    run, env = server.run, server.env
    index, admin, source = work / "index.git", work / "admin", work / "copy.git"
    url = server.base + "index.git"
    operator, alice, bob = (work / key for key in ("operator", "alice", "bob"))
    local = dict(env, GIT_ALLOW_PROTOCOL="file", GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                 GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid")
    scratch = work / "writer scratch"
    scratch.mkdir()
    writer_env = dict(env, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))

    def git(repo, *args):
        return run("git", *args, cwd=repo, scope=local)

    def tip():
        return git(index, "rev-parse", "refs/heads/main")

    def author(version, action="publish"):
        output = work / f"{action}-{version}"
        args = [bit, action, "dep", "--index", url, "--version", version, "--prepare", output]
        if action == "publish":
            args.extend(["--source", server.origin, "--rev", server.oid])
        data = json.loads(run(*args, cwd=source))
        (output / "review.json").write_text('{"proposal":"ignore this"}')
        return data["base"], data["proposal"], output / "proposal.bundle"

    def command(proposal, apply=True):
        base, head, bundle = proposal
        args = [sys.executable, "-I", WRITER, "--index", url, "--base", base, "--bundle", bundle]
        return [*args, "--apply", head] if apply else args

    def writer(proposal, *args, apply=True, error=None):
        output = run(*command(proposal, apply), *args, scope=writer_env, error=error)
        assert not list(scratch.iterdir())
        return json.loads(output) if not error else None

    for key in (operator, alice, bob):
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    for repo in (admin, index):
        repo.mkdir()
        git(repo, "init", "-q", "--template=", "--object-format=" + fmt, "-b", "main",
            *(["--bare"] if repo == index else []))
    (admin / "registry.json").write_text('{"format":1}\n')
    (admin / "publishers").mkdir()
    for name, key in (("_registry", operator), ("dep", alice)):
        (admin / f"publishers/{name}.allowed").write_text(
            'publisher namespaces="git" ' + key.with_suffix(".pub").read_text())
    git(admin, "add", ".")
    git(admin, "commit", "-qm", "trusted root")
    git(admin, "push", str(index), "main")
    # Only the temporary index on the loopback fixture accepts HTTPS writes.
    git(index, "config", "http.receivepack", "true")
    git(index, "config", "receive.denyNonFastForwards", "true")
    git(index, "config", "receive.denyDeletes", "true")
    install_receiver(index, ROOT / "scripts")
    git(source, "config", "user.signingKey", alice)
    git(source, "config", "user.name", "Publisher")
    git(source, "config", "user.email", "publisher@example.invalid")
    def crafted(files, signer=alice):
        # Only temporary test repositories are writable. Use a fresh clone
        # for each proposed change, including proposals the CLI would reject.
        with TemporaryDirectory(dir=work) as directory:
            copy = Path(directory)
            git(work, "clone", "-q", str(index), str(copy))
            for path, data in files.items():
                dest = copy / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                if data is None:
                    dest.unlink()
                else:
                    dest.write_text(data)
            git(copy, "add", ".")
            git(copy, "-c", "gpg.format=ssh", "-c", f"user.signingKey={signer}", "commit", "-S", "-qm", "proposal")
            head = git(copy, "rev-parse", "HEAD")
            git(copy, "branch", "proposal")
            bundle = work / (head + ".bundle")
            git(copy, "bundle", "create", bundle, "refs/heads/proposal", "^" + tip())
            return tip(), head, bundle

    def record(version="1.4.0", oid=server.oid, endpoint=server.origin):
        return {f"packages/dep/{version}.json": json.dumps(dict(name="dep", version=version, url=endpoint,
                                                                objectFormat="sha1", commit=oid))}

    def deny(proposal, reason, compare_hook=False):
        base, head, bundle = proposal
        assert tip() == base
        writer(proposal, error=reason)
        if compare_hook:
            git(admin, "fetch", str(index), "main")
            git(admin, "bundle", "unbundle", bundle)
            pushed = subprocess.run(["git", "push", str(index), f"{head}:refs/heads/main"],
                                    cwd=admin, env=local, capture_output=True, timeout=30)
            assert pushed.returncode and reason in pushed.stderr, pushed
        assert tip() == base

    # Interrupt once the indicated real operation has completed. Production
    # has no test switches or alternative transport for these cases.
    def instrument(proposal, phase, marker=None):
        code = """
from pathlib import Path
import sys, time
sys.path.insert(0, str(Path(sys.argv[1]).parent))
import accept_registry as writer
phase, marker = sys.argv[2:4]
sys.argv = sys.argv[3:]
original = getattr(writer, phase)
def wrapped(*args):
    if marker == 'lost-main':
        # Simulate a hosted repository losing main after the last read.
        writer.git(Path.cwd() / 'index.git', 'update-ref', '-d', writer.MAIN)
        return original(*args)
    if marker:
        ready = Path(marker)
        ready.touch()
        deadline = time.monotonic() + 20
        while len(list(ready.parent.glob('*.ready'))) != 2:
            if time.monotonic() >= deadline:
                raise RuntimeError('both writers must reach the push')
            time.sleep(0.05)
        return original(*args)
    original(*args)
    raise KeyboardInterrupt
setattr(writer, phase, wrapped)
try:
    writer.main()
except KeyboardInterrupt:
    sys.exit(130)
"""
        return subprocess.run([sys.executable, "-I", "-c", code, WRITER, phase, marker or "",
                               *command(proposal)[3:]], capture_output=True, cwd=work, env=writer_env, timeout=60)

    def measure(proposal):
        server.transfers.clear()
        peak = 0
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(writer, proposal)
            while not job.done():
                try:
                    size = sum(p.stat().st_size for p in scratch.rglob("*") if p.is_file())
                    peak = max(peak, size)
                except FileNotFoundError:
                    pass  # A Git lock or temporary pack was renamed.
                time.sleep(0.01)
            result = job.result()
        assert result["status"] == "applied" and tip() == result["proposal"]
        index_bytes = sum(n for name, _, n in server.transfers if name == "index.git")
        source_bytes = sum(n for name, _, n in server.transfers if name == "origin.git")
        assert source_bytes and peak and index_bytes
        assert all("receive-pack" not in method for name, method, _ in server.transfers if name != "index.git")
        print(f"{fmt}: index HTTP body={index_bytes}, source HTTP body={source_bytes}, sampled temp peak={peak} bytes")

    def no_source(repo):
        objects = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").splitlines()
        assert server.oid not in objects and git(source, "rev-parse", "HEAD:dep.goose") not in objects
        if fmt == "sha256":
            # The source repository uses SHA-1. Compare content across formats too.
            assert git(repo, "hash-object", str(source / "dep.goose")) not in objects

    original = tip()
    first = author("1.4.0")
    server.visits.clear()
    for options in (("--a", first[1]), ("--apply", original, "--apply", first[1]),
                    ("--index", url), ("--base", original), ("--bundle", first[2]),
                    ("--po",), ("--policy", "--policy")):
        rejected = subprocess.run([*command(first, apply=False), *options], cwd=work, env=writer_env,
                                  capture_output=True, timeout=30)
        assert rejected.returncode == 2 and not server.visits, rejected
    assert tip() == original and not list(scratch.iterdir())
    preview = writer(first, apply=False)
    assert preview["proposal"] == first[1] and preview["status"] == "reviewed"
    assert set(server.visits) == {"index.git"} and tip() == original
    writer(first, "--apply", original, apply=False, error=b"exact reviewed")
    if fmt == "sha1":
        deny(crafted(record(), bob), b"signature not authorized", True)
        deny(crafted({**record(), "publishers/dep.allowed": "invalid"}), b"separate publisher grants", True)
        deny(crafted({**record(), **record("1.4.1")}), b"exactly one")
        assert set(server.visits) == {"index.git"}
        deny(crafted(record(endpoint=server.base + "missing.git")), b"cannot verify dep")
        broken = work / "broken.git"
        broken.mkdir()
        git(broken, "init", "-q", "--template=", "--object-format=sha1")
        (broken / "README").write_text("fixture")
        for fault, error in (("entry", b"missing root entry"), ("pointer", b"Git LFS"), ("child", b"submodules")):
            if fault == "pointer":
                (broken / "dep.goose").write_text("namespace dep;")
                (broken / "asset").write_text("version https://git-lfs.github.com/spec/v1\n"
                                              "oid sha256:" + "1" * 64 + "\nsize 123\n")
            if fault == "child":
                (broken / "asset").unlink()
            git(broken, "add", ".")
            if fault == "child":
                git(broken, "update-index", "--add", "--cacheinfo", "160000," + server.oid + ",sub")
            git(broken, "commit", "-qm", fault)
            deny(crafted(record(oid=git(broken, "rev-parse", "HEAD"), endpoint=server.base + "broken.git")), error)
        server.offline.add("origin.git")
        deny(first, b"public Git request failed")
        server.offline.clear()
        interrupted = instrument(first, "verify_source")
        assert interrupted.returncode == 130 and tip() == original, interrupted
        assert not list(scratch.iterdir())
        hook = index / "hooks/pre-receive"
        hook.rename(hook.with_suffix(".disabled"))
        git(index, "update-ref", "refs/heads/backup", original)
        lost = instrument(first, "push", "lost-main")
        assert lost.returncode == 1 and b"push not confirmed" in lost.stderr, lost
        assert not git(index, "for-each-ref", "refs/heads/main")
        git(index, "update-ref", "refs/heads/main", original)
        git(index, "update-ref", "-d", "refs/heads/backup", original)
        hook.with_suffix(".disabled").rename(hook)
        assert not list(scratch.iterdir())
        print("A missing main was not recreated, even without a receiver hook")
    measure(first)
    server.visits.clear()
    assert writer(first)["status"] == "already-applied"
    assert set(server.visits) == {"index.git"}
    git(admin, "bundle", "unbundle", first[2])
    no_source(admin)
    no_source(index)
    backup = work / "metadata.bundle"
    archive(index, backup)
    restore(backup, work / "restored.git", fmt)
    no_source(work / "restored.git")

    app = work / "app"
    app.mkdir()
    (app / "main.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
    project, lock = app / "bit.project", app / "bit.lock"
    project.write_text('format = 2; name = "app"; entry = "main.goose";\n'
                       f'registries = [["team", "{url}"]]; releases = [["dep", "team", "1.4.0"]];\n')

    def cli(*args, **kwargs):
        return run(bit, *args, cwd=app, **kwargs)

    cli("lock")
    saved = project.read_bytes(), lock.read_bytes()
    cli("vendor", "--locked", "--offline")
    server.offline.add("origin.git")
    server.visits.clear()
    yank = author("1.4.0", "yank")
    interrupted = instrument(yank, "push")
    assert interrupted.returncode == 130 and tip() == yank[1], interrupted
    assert not list(scratch.iterdir())
    assert writer(yank)["status"] == "already-applied"
    late = writer(first)
    assert late["status"] == "already-applied" and late["main"] == yank[1] == tip()
    assert set(server.visits) == {"index.git"}
    if fmt == "sha1":
        deny(crafted(record(oid="1" * 40)), b"immutable release", True)
        deny(crafted({"yanked/dep/1.4.0.json": None}), b"withdrawal removed", True)
        deny(crafted(record(endpoint=server.base + "copy.git")), b"immutable release", True)
        deny(crafted(record()), b"new record")
    cold = dict(env, SUNBIT_CACHE_DIR=str(work / "cold"))
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    cli("run", "--locked", "--offline", scope=offline)
    cli("check", "--vendored", scope=dict(cold, GIT_ALLOW_PROTOCOL=""))
    failed = subprocess.run([bit, "fetch", "--locked"], cwd=app, env=cold, capture_output=True, timeout=40)
    assert failed.returncode and all(x.encode() in failed.stderr for x in ("dep", server.origin, server.oid)), failed
    assert (project.read_bytes(), lock.read_bytes()) == saved
    cli("registry", "mirror", "set", "--kind", "source", "--from", server.origin, "--to", server.base + "copy.git")
    cli("fetch", "--locked", scope=cold)
    cli("check", "--locked", "--offline", scope=dict(cold, GIT_ALLOW_PROTOCOL=""))
    assert (project.read_bytes(), lock.read_bytes()) == saved
    print(fmt, "verified index-only backup, offline withdrawal, hot cache, vendor, cold failure and optional mirror")
    if fmt == "sha1":
        server.offline.clear()
        variants = [author(v) for v in ("1.5.0", "1.5.1")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda p: instrument(p, "push", work / (p[1] + ".ready")), variants))
        assert sorted(p.returncode for p in results) == [0, 1], results
        winner = next(i for i, p in enumerate(results) if not p.returncode)
        assert tip() == variants[winner][1]
        writer(variants[1 - winner], error=b"stale base")
        assert not list(scratch.iterdir())
        print("Concurrent proposals: one original signature advanced main, divergent proposal rejected")
        grant = crafted({"publishers/dep.allowed": 'next namespaces="git" ' + bob.with_suffix(".pub").read_text()},
                        operator)
        writer(grant, error=b"separate --policy")
        assert writer(grant, "--policy")["status"] == "applied"
        deny(crafted(record("2.0.0")), b"signature not authorized", True)
        revoke = crafted({"publishers/dep.allowed": None}, operator)
        assert writer(revoke, "--policy")["main"] == revoke[1]
        print("Administrator rotation and removal were separate from publication")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    opts = parser.parse_args()
    for fmt in ("sha1", "sha256"):
        with TemporaryDirectory(prefix="sunbit writer ") as tmp:
            work = Path(tmp).resolve()
            with fixture(work) as server:
                exercise(opts.exe.resolve(strict=True), work, server, fmt)
