"""Exercise public index grants, publication and withdrawal with real SSH signatures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch


def install_receiver(served, scripts):
    hooks = served / "hooks"
    hooks.mkdir(exist_ok=True)
    shutil.copyfile(scripts / "check_registry.py", hooks / "check_registry.py")
    hook = hooks / "pre-receive"
    if os.name == "nt":
        # Git for Windows runs shell hooks. A working python.exe can coexist
        # with the Microsoft Store's nonfunctional python3 execution alias.
        receiver = hooks / "public_registry_pre_receive.py"
        shutil.copyfile(scripts / receiver.name, receiver)
        hook.write_text("#!/bin/sh\nexec " + shlex.join([Path(sys.executable).as_posix(), "-I", receiver.as_posix()])
                        + "\n", encoding="utf-8", newline="\n")
    else:
        shutil.copyfile(scripts / "public_registry_pre_receive.py", hook)
    hook.chmod(0o755)


def archive(repo, bundle):
    subprocess.run(["git", "-C", repo, "bundle", "create", bundle, "refs/heads/main"],
                   check=True, timeout=30)


def restore(bundle, target, fmt):
    # Start empty: verifying against the publisher's object store could mask
    # an incremental archive with missing prerequisites.
    subprocess.run(["git", "init", "-q", "--bare", "--template=", f"--object-format={fmt}",
                    "-b", "main", target], check=True, timeout=30)
    for args in (["bundle", "verify", bundle],
                 ["fetch", "-q", "--no-tags", bundle, "refs/heads/main:refs/heads/main"]):
        result = subprocess.run(["git", "-C", target, *args], capture_output=True, timeout=30)
        result.check_returncode()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def recover(root, backup, index_format, scripts, anchor, tip, url, oid):
    tools = ("public_registry_pre_receive.py", "check_registry.py", "verify_registry_restore.py")
    hashes = {name: digest(scripts / name) for name in tools}
    served = root / "restored.git"
    source = root / "restored-source.git"
    damaged = root / "incomplete-source.git"
    stale = root / "stale.git"
    # Truncate only a disposable copy. A readable bundle header alone
    # does not prove that its pack can actually populate a fresh mirror.
    truncated = root / "truncated.bundle"
    truncated.write_bytes((backup / "index.bundle").read_bytes()[:-24])
    partial = root / "partial.git"
    try:
        restore(truncated, partial, index_format)
    except subprocess.CalledProcessError as error:
        assert error.cmd[3] in ("bundle", "fetch"), error
        assert subprocess.run(["git", "-C", partial, "show-ref", "--verify", "--quiet",
                               "refs/heads/main"], timeout=30).returncode == 1
    else:
        raise AssertionError("a truncated bundle produced a usable index")
    restore(backup / "before-withdrawal.bundle", stale, index_format)
    restore(backup / "older-source.bundle", damaged, "sha1")

    def verify(index, mirror, expected=None, trust=anchor):
        result = subprocess.run([sys.executable, "-I", scripts / "verify_registry_restore.py",
                                 "--index", index, "--root", trust, "--head", tip,
                                 "--source", url, mirror], capture_output=True, timeout=90)
        if expected:
            assert result.returncode == 1 and expected in result.stderr, result
        else:
            assert result.returncode == 0 and b"5 signed changes, 3 releases (1 withdrawn)" in result.stdout, result

    verify(stale, damaged, b"recorded checkpoint")
    start = time.monotonic()
    restore(backup / "index.bundle", served, index_format)
    restore(backup / "source.bundle", source, "sha1")
    assert subprocess.check_output(["git", "-C", source, "rev-parse", "main"], text=True).strip() == oid
    verify(served, source)
    install_receiver(served, scripts)
    restored_seconds = time.monotonic() - start
    hooks = served / "hooks"
    receiver = "public_registry_pre_receive.py" if os.name == "nt" else "pre-receive"
    assert digest(hooks / receiver) == hashes["public_registry_pre_receive.py"]
    assert digest(hooks / "check_registry.py") == hashes["check_registry.py"]
    verify(served, source, b"trusted root", trust=tip)
    verify(served, damaged, b"example@1.2.0: missing or unretained source " + oid.encode())
    return served, source, damaged, hashes, restored_seconds


def exercise(root, bit, index_format, scripts, check, recovery):
    repo = root / "index"
    served = root / "public.git"
    repo.mkdir()
    env = os.environ.copy()
    env.pop("SUNBIT_CACHE_DIR", None)
    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args], env=env, text=True).strip()

    def identity(name):
        path = root / name
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)
        return path

    def grant(name, key):
        (repo / "publishers" / (name + ".allowed")).write_text(
            'publisher namespaces="git" ' + key.with_suffix(".pub").read_text(), encoding="utf-8")

    def commit(key=None):
        git("add", ".")
        signing = ["-c", "gpg.format=ssh", "-c", f"user.signingkey={key}"] if key else []
        git(*signing, "commit", "-qm", "submission", *(["-S"] if key else []))
        return git("rev-parse", "HEAD")

    def denied(base, reason):
        try:
            check(repo, "HEAD", base, public=True)
        except ValueError as error:
            assert reason in str(error), error
        else:
            raise AssertionError("unauthorized registry edit accepted")
        pushed = subprocess.run(["git", "-C", repo, "push", str(served), "HEAD:refs/heads/main"],
                                capture_output=True, env=env)
        assert pushed.returncode and reason.encode() in pushed.stderr, pushed.stderr
        assert git("--git-dir", str(served), "rev-parse", "main") == base
        git("reset", "--hard", base)

    git("init", "-q", "--template=", f"--object-format={index_format}", "-b", "main")
    git("config", "user.name", "Same Display Name")
    git("config", "user.email", "same@example.invalid")
    admin, alice, bob = (identity(name) for name in ("admin", "alice", "bob"))
    (repo / "registry.json").write_text('{"format":1}\n')
    (repo / "publishers").mkdir()
    grant("_registry", admin)
    anchor = base = commit()
    if recovery:
        backup = root / "backup"
        backup.mkdir()
        admin_policy = digest(repo / "publishers/_registry.allowed")
    subprocess.run(["git", "init", "-q", "--bare", "--template=", f"--object-format={index_format}", "-b", "main", served],
                   env=env, check=True)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    install_receiver(served, scripts)
    grant("example", alice)
    commit(bob)
    denied(base, "not authorized")
    grant("example", alice)
    grant("other", bob)
    tip = commit(admin)
    assert check(repo, tip, base, public=True) == (0, 0)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    base = tip
    source = root / "source"
    source.mkdir()
    subprocess.run(["git", "-C", source, "init", "-q", "--template=", "--object-format=sha1", "-b", "main"], check=True, env=env)
    def source_revision(value):
        (source / "example.goose").write_text(f"namespace example;\nfn value() -> i64 {{ return {value}; }}\n")
        cmd = ["git", "-C", source]
        subprocess.run([*cmd, "add", "."], check=True, env=env)
        subprocess.run([*cmd, "-c", "user.name=Publisher", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "library"], check=True, env=env)
        return subprocess.check_output([*cmd, "rev-parse", "HEAD"], text=True, env=env).strip()

    older = source_revision(11)
    if recovery:
        archive(source, backup / "older-source.bundle")
    oid = source_revision(17)
    record = repo / "packages/example/1.2.0.json"
    release = dict(name="example", version="1.2.0", url="https://example.org/team/lib.git",
                   objectFormat="sha1", commit=oid)
    def publish(key, source=None):
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({**release, "url": source or release["url"]}))
        return commit(key)

    publish(None)
    denied(base, "SSH-signed")
    publish(bob)
    denied(base, "not authorized")
    other = repo / "packages/other/1.2.0.json"
    other.parent.mkdir(parents=True)
    other.write_text(json.dumps({**release, "name": "other"}))
    publish(alice)
    denied(base, "signature not authorized for other")
    for url in ("file:///tmp/private", "https://example.org:70000/lib.git", "https://example.org/lib.git?"):
        publish(alice, url)
        denied(base, "HTTPS")
    grant("example", bob)
    publish(bob)
    denied(base, "separate publisher grants")
    record.parent.mkdir(parents=True, exist_ok=True)
    for version in ("1.1.0", "2.0.0"):
        record.with_name(version + ".json").write_text(json.dumps({**release, "version": version, "commit": older}))
    tip = publish(alice)
    assert check(repo, tip, base, public=True) == (3, 0)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    original_client = client = root / "consumer"
    client.mkdir()
    (client / "bit.project").write_text('format = 3;\nname = "client";\nentry = "main.goose";\n'
                                        'registries = [["public", "https://example.org/index.git"]];\n'
                                        'releases = [["example", "public", "^1.0.0"]];\n')
    (client / "main.goose").write_text("import example;\nfn main() { print(example::value()); }\n")
    # Route the two public URLs to real local Git repositories for this fixture.
    def consume(*args, offline=False, home="cache", mirror=None, project=None):
        settings = dict(env, GIT_CONFIG_COUNT="2", SUNBIT_HOME=str(root / home),
                        GIT_ALLOW_PROTOCOL="" if offline else "file",
                        GIT_CONFIG_KEY_0=f"url.{served.as_uri()}.insteadOf",
                        GIT_CONFIG_VALUE_0="https://example.org/index.git",
                        GIT_CONFIG_KEY_1=f"url.{(mirror or source).as_uri()}.insteadOf",
                        GIT_CONFIG_VALUE_1=release["url"])
        return subprocess.run([bit, *args], cwd=project or client, env=settings, capture_output=True, timeout=90)

    consume("lock").check_returncode()
    locked = (client / "bit.lock").read_bytes()
    selected = json.loads(locked)["packages"][0]
    assert (selected["version"], selected["commit"]) == ("1.2.0", oid), selected
    base = tip
    publish(alice, "https://example.org/replacement")
    denied(base, "immutable release")
    marker = repo / "yanked/example/1.2.0.json"
    def withdraw(key):
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps(dict(name="example", version="1.2.0")))
        return commit(key)

    withdraw(bob)
    denied(base, "not authorized")
    if recovery:
        successor = identity("successor")
        grant("_registry", successor)
        base = commit(admin)
        git("push", "-q", str(served), "HEAD:refs/heads/main")
        grant("example", bob)
        commit(admin)
        denied(base, "not authorized")
        admin = successor
    grant("example", bob)
    tip = commit(admin)
    assert check(repo, tip, base, public=True) == (3, 0)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    base = tip
    withdraw(alice)
    denied(base, "not authorized")
    if recovery:
        archive(served, backup / "before-withdrawal.bundle")
    tip = withdraw(bob)
    assert check(repo, tip, base, public=True) == (3, 1)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    if recovery:
        # Only Git objects reachable from main enter the backup. The test
        # identities and the publisher's checkout stay outside it.
        archive(served, backup / "index.bundle")
        archive(source, backup / "source.bundle")
        primary = served
        served, source, damaged, hashes, restored_seconds = recover(
            root, backup, index_format, scripts, anchor, tip, release["url"], oid)
        missing = consume("fetch", "--locked", home="missing", mirror=damaged)
        assert (missing.returncode == 1 and b"cannot fetch example" in missing.stderr
                and oid.encode() in missing.stderr), missing
        assert (client / "bit.lock").read_bytes() == locked

        # Probe the installed receiver on the recovered copy, not the primary.
        grant("example", alice)
        commit(alice)
        denied(tip, "not authorized")
        publish(bob, "https://example.org/replacement")
        denied(tip, "immutable release")
        assert git("--git-dir", str(primary), "rev-parse", "main") == tip

        # The original project remains untouched, including its old cache.
        cold = root / "cold"
        cold.mkdir()
        for name in ("bit.project", "main.goose", "bit.lock"):
            shutil.copyfile(client / name, cold / name)
        consume("fetch", "--locked", home="cold-home", project=cold).check_returncode()
        result = consume("run", "--locked", "--offline", offline=True, home="cold-home", project=cold)
        assert result.returncode == 0 and result.stdout.splitlines() == [b"17"], result
        assert (cold / "bit.lock").read_bytes() == locked

    result = consume("run", "--locked", "--offline", offline=True)
    assert result.returncode == 0 and result.stdout.splitlines() == [b"17"], result
    binary = client / ("locked-example" + bit.suffix)
    consume("build", "--locked", "--offline", "-o", binary, offline=True).check_returncode()
    assert subprocess.check_output([binary], cwd=client, timeout=30).splitlines() == [b"17"]
    assert (client / "bit.lock").read_bytes() == locked
    if recovery:
        fresh = root / "fresh"
        fresh.mkdir()
        for name in ("bit.project", "main.goose"):
            shutil.copyfile(client / name, fresh / name)
        consume("lock", home="fresh-home", project=fresh).check_returncode()
        picked = json.loads((fresh / "bit.lock").read_bytes())["packages"][0]
        assert (picked["version"], picked["indexCommit"], picked["commit"]) == ("1.1.0", tip, older), picked
        result = consume("run", "--locked", "--offline", offline=True, home="fresh-home", project=fresh)
        assert result.returncode == 0 and result.stdout.splitlines() == [b"11"], result
        print("Recovery " + json.dumps(dict(indexFormat=index_format, root=anchor, main=tip,
              adminPolicySha256=admin_policy, toolsSha256=hashes, sourceHead=oid, previousSource=older,
              restoreSeconds=round(restored_seconds, 3), coldLocked=17, warmLocked=17, fresh=11)), flush=True)

        # Keep the original lock and manifest intact for the whole drill.
        client = cold
    manifest = client / "bit.project"
    original = manifest.read_bytes()
    manifest.write_bytes(original.replace(b"^1.0.0", b"~1.2.0"))
    result = consume("lock", "--update", "example")
    assert result.returncode == 1 and b"no active release" in result.stderr, result
    assert (client / "bit.lock").read_bytes() == locked
    (client / "bit.lock").unlink()
    result = consume("lock")
    assert result.returncode == 1 and b"no active release" in result.stderr and not (client / "bit.lock").exists(), result
    manifest.write_bytes(original)
    consume("lock").check_returncode()
    selected = json.loads((client / "bit.lock").read_bytes())["packages"][0]
    assert (selected["version"], selected["commit"]) == ("1.1.0", older), selected
    assert (original_client / "bit.project").read_bytes() == original
    if recovery:
        assert (original_client / "bit.lock").read_bytes() == locked


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--recovery", action="store_true", help="also restore and verify independent Git bundles")
    parser.add_argument("--scripts-dir", type=Path, default=Path(__file__).resolve().parents[1] / "scripts",
                        help="directory containing the registry verifier and receive hook under test")
    args = parser.parse_args()
    scripts = args.scripts_dir.resolve(strict=True)
    sys.path.insert(0, str(scripts))
    from check_registry import check
    # The verifier, fixture commits and receive hooks must all start from the
    # same private Git configuration, including when invoked from a Git hook.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.pop("SUNBIT_CACHE_DIR", None)
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
    with patch.dict(os.environ, env, clear=True):
        for index_format in ("sha1", "sha256"):
            with TemporaryDirectory() as tmp:
                exercise(Path(tmp).resolve(), args.exe.resolve(), index_format, scripts, check, args.recovery)
    print("Signed SHA-1 and SHA-256 indexes: unauthorized push refused; ^1.0.0 selected 1.2.0; "
          "withdrawn lock rebuilt to print 17; failed update preserved it; fresh lock selected 1.1.0.")
