"""Run the author commands against isolated HTTPS remotes and real SSH signatures."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from registry_https import fixture


def exercise(bit, work, server, fmt):
    run, base = server.run, server.base
    index = work / "index.git"
    author = work / "copy.git"
    index_url, source = base + "index.git", base + "origin.git"
    env = dict(server.env, GIT_AUTHOR_NAME="Author", GIT_COMMITTER_NAME="Author",
               GIT_AUTHOR_EMAIL="a@example.invalid", GIT_COMMITTER_EMAIL="a@example.invalid")
    a, b = work / "signing A", work / "signing B"
    for key in (a, b):
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)

    def git(repo, *args):
        return run("git", *args, cwd=repo, scope=env)

    def commit(repo):
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "test")
        return git(repo, "rev-parse", "HEAD")

    def grant(key):
        (index / "publishers/dep.allowed").write_text(
            'author namespaces="git" ' + key.with_suffix(".pub").read_text())
        return commit(index)

    index.mkdir()
    git(index, "init", "-q", "--template=", "--object-format=" + fmt, "-b", "main")
    (index / "registry.json").write_text('{"format":1}\n')
    (index / "publishers").mkdir()
    first = grant(a)
    git(index, "branch", "archive/refs/heads/main", first)
    git(author, "config", "user.signingKey", a)
    git(author, "config", "user.name", "Local Author")
    git(author, "config", "user.email", "local@example.invalid")
    manifest = author / "bit.project"
    manifest.write_text('format = 1; name = "dep"; entry = "dep.goose";\n')
    (author / "dep.build").write_text('c_libs = ["example"]; cmake_target = "never_run";\n')
    (author / "CMakeLists.txt").write_text('message(FATAL_ERROR "never run a package build")\n')
    oid = commit(author)
    manifest.write_text("dirty local manifest")
    (author / "dep.goose").write_text("dirty local source")
    lock = author / "bit.lock"
    lock.write_bytes(b"original lock")
    out = work / "signed output"
    trace = work / "git.trace"
    env["GIT_TRACE2_EVENT"] = str(trace)

    def state():
        return [(p.relative_to(author), p.read_bytes()) for p in sorted(author.rglob("*"))
                if p.is_file() and ".git/objects/" not in p.as_posix()]

    def args(verb="publish", rev=oid, name="dep", version="1.2.3", url=source, target=index_url):
        return [bit, verb, name, "--index", target, "--version", version,
                *(["--source", url, "--rev", rev] if verb == "publish" else [])]

    def cli(*argv, scope=env, **kwargs):
        scope = {k: v for k, v in scope.items() if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}
        return run(*argv, cwd=author, scope=scope, **kwargs)

    def reject(error, *mode, scope=env, **kwargs):
        trace.write_bytes(b"")
        cli(*args(**kwargs), *(mode or ("--prepare", out)), error=error, scope=scope)
        assert not out.exists()
        assert '"commit-tree"' not in trace.read_text(), error

    before = state()
    preview = json.loads(cli(*args(), "--dry-run"))
    assert preview["base"] == first and preview["proposal"] is None and preview["sourceCommit"] == oid
    assert preview["requirements"]["hostLibraries"] == ["example"]
    assert preview["requirements"]["cmakeTarget"] == "never_run"
    assert "ignored" in preview["requirements"]["notice"] and '"commit-tree"' not in trace.read_text()
    reject(b"choose exactly", "--dry-run", "--prepare", out)
    reject(b"duplicate", "--dry-run", "--dry-run")
    reject(b"full lowercase", rev=oid[:12])
    reject(b"non-reserved", name="fn")
    reject(b"MAJOR.MINOR.PATCH", version="01.2.3")
    reject(b"public HTTPS", url=author.as_uri())
    reject(b"public HTTPS", target="https://localhost/index.git")
    reject(b"public HTTPS", url="https://user@host.example/dep")
    reject(b"missing trusted publisher policy", name="unregistered")
    reject(b"does not exist", verb="yank")
    reject(b"public Git request failed", url=base + "missing.git")
    reject(b"public Git request failed", url=base + "redirect.git")
    reject(b"new directory", "--prepare", author)
    assert state() == before and git(index, "rev-parse", "HEAD") == first

    if fmt == "sha1":
        # Manufacture independent committed snapshots. Keep the real working
        # tree dirty throughout, including the source and project lock.
        bad = work / "invalid.git"
        bad.mkdir()
        git(bad, "init", "-q", "--template=", "--object-format=sha1")
        broken = base + "invalid.git"
        (bad / "readme").touch()
        reject(b"missing root entry", rev=commit(bad), url=broken)
        (bad / "dep.goose").write_text("namespace dep; fn answer(")
        reject(b"dep.goose", rev=commit(bad), url=broken)
        (bad / "dep.goose").write_text("namespace dep; fn answer() -> i32 { return 1; }")
        (bad / "bit.project").write_text('format=1; name="other"; entry="dep.goose";')
        reject(b"bit.project must name", rev=commit(bad), url=broken)
        (bad / "bit.project").unlink()
        (bad / "dep.build").write_text("c_libs = 3;")
        reject(b"c_libs", rev=commit(bad), url=broken)
        (bad / "dep.build").unlink()
        (bad / "asset").write_text("version https://git-lfs.github.com/spec/v1\n"
                                   "oid sha256:" + "1" * 64 + "\nsize 10\n")
        reject(b"Git LFS", rev=commit(bad), url=broken)
        (bad / "asset").unlink()
        git(bad, "add", ".")
        git(bad, "update-index", "--add", "--cacheinfo", "160000," + oid + ",sub")
        git(bad, "commit", "-qm", "child")
        reject(b"submodules", rev=git(bad, "rev-parse", "HEAD"), url=broken)

        tools = work / "tools"
        tools.mkdir()
        if os.name != "nt":
            for tool in ("python3", "git"):
                (tools / tool).symlink_to(shutil.which(tool))
            reject(b"ssh-keygen is required", scope=dict(env, PATH=str(tools)))
            # End the driver during a slow source fetch. A surviving helper
            # must clean up without ever publishing its output.
            scratch = work / "cancel"
            scratch.mkdir()
            with subprocess.Popen([*args(url=base + "slow.git"), "--prepare", out],
                                  cwd=author, env=dict(env, TMPDIR=str(scratch)),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                try:
                    assert server.paused.wait(15)
                    process.terminate()
                finally:
                    server.resume.set()
                process.communicate(timeout=15)
                assert process.returncode != 0
            deadline = time.monotonic() + 15
            while any(scratch.iterdir()) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert not any(scratch.iterdir()) and not out.exists()
        # Only the public half is available. No key is loaded into a user agent.
        absent = work / "absent"
        shutil.copyfile(a.with_suffix(".pub"), absent.with_suffix(".pub"))
        git(author, "config", "user.signingKey", absent)
        cli(*args(), "--prepare", out, error=b"SSH signing failed", scope=dict(env, SSH_AUTH_SOCK=""))
        git(author, "config", "user.signingKey", a)
        assert not out.exists() and state() == before
        print("Preflight errors, interrupted fetch and failed signing left the author and index intact")

    def restore(verb, output, parent, prefix):
        trace.write_bytes(b"")
        result = json.loads(cli(*args(verb), "--prepare", output))
        assert result == json.loads((output / "review.json").read_bytes())
        assert result["base"] == parent and result["sourceCommit"] == oid
        bundle = output / "proposal.bundle"
        fresh = work / ("fresh-" + verb)
        fresh.mkdir()
        git(fresh, "init", "-q", "--bare", "--template=", "--object-format=" + fmt)
        empty = subprocess.run(["git", "bundle", "verify", bundle], capture_output=True, cwd=fresh, env=env)
        assert empty.returncode and parent.encode() in empty.stderr
        git(fresh, "fetch", "-q", index_url, "refs/heads/main:refs/heads/main")
        git(fresh, "bundle", "verify", bundle)
        head = result["proposal"]
        assert git(fresh, "bundle", "list-heads", bundle) == head + " refs/heads/proposal"
        git(fresh, "-c", "protocol.file.allow=always", "bundle", "unbundle", bundle)
        assert git(fresh, "show", "-s", "--format=%an <%ae>", head) == "Local Author <local@example.invalid>"
        assert git(fresh, "rev-list", "-n1", "--parents", head) == head + " " + parent
        path = prefix + "/dep/1.2.3.json"
        assert git(fresh, "diff", "--name-only", parent, head) == path
        assert result["record"] == json.loads(git(fresh, "show", head + ":" + path))
        checked = run(sys.executable, "-I", ROOT / "scripts/check_registry.py", "--repo", fresh,
                      "--base", parent, "--head", head, "--public", scope=env)
        assert "Verified 1 release" in checked and git(index, "rev-parse", "HEAD") == parent
        assert '"push"' not in trace.read_text()
        return bundle, head

    def accept(bundle, head):
        git(index, "bundle", "unbundle", bundle)
        git(index, "merge", "--ff-only", head)

    bundle, head = restore("publish", out, first, "packages")
    assert state() == before
    accept(bundle, head)
    out = work / "second"
    reject(b"already exists")
    rotated = grant(b)
    reject(b"not authorized", verb="yank")
    git(author, "config", "user.signingKey", b)
    before = state()
    server.offline.add("origin.git")
    server.visits.clear()
    withdrawn = json.loads(cli(*args("yank"), "--dry-run"))
    assert withdrawn["record"] == {"name": "dep", "version": "1.2.3"}
    bundle, head = restore("yank", out, rotated, "yanked")
    assert "origin.git" not in server.visits and state() == before
    accept(bundle, head)
    out = work / "retry"
    reject(b"already withdrawn", verb="yank")
    reject(b"already withdrawn")
    print(fmt, "signed publication and withdrawal restored against original parents, rotated grant passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    opts = parser.parse_args()
    for fmt in ("sha1", "sha256"):
        with TemporaryDirectory(prefix="sunbit publish ") as tmp:
            work = Path(tmp).resolve()
            with fixture(work) as server:
                exercise(opts.exe.resolve(strict=True), work, server, fmt)
