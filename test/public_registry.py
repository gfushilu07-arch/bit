"""Exercise public index grants, publication and withdrawal with real SSH signatures."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def exercise(root, bit, index_format, scripts, check):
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
    base = commit()
    subprocess.run(["git", "init", "-q", "--bare", "--template=", f"--object-format={index_format}", "-b", "main", served],
                   env=env, check=True)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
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
    subprocess.run(["git", "-C", source, "init", "-q", "--template=", "--object-format=sha1"], check=True, env=env)
    def source_revision(value):
        (source / "example.goose").write_text(f"namespace example;\nfn value() -> i64 {{ return {value}; }}\n")
        cmd = ["git", "-C", source]
        subprocess.run([*cmd, "add", "."], check=True, env=env)
        subprocess.run([*cmd, "-c", "user.name=Publisher", "-c", "user.email=test@example.invalid",
                        "commit", "-qm", "library"], check=True, env=env)
        return subprocess.check_output([*cmd, "rev-parse", "HEAD"], text=True, env=env).strip()

    older = source_revision(11)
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
    client = root / "consumer"
    client.mkdir()
    (client / "bit.project").write_text('format = 3;\nname = "client";\nentry = "main.goose";\n'
                                        'registries = [["public", "https://example.org/index.git"]];\n'
                                        'releases = [["example", "public", "^1.0.0"]];\n')
    (client / "main.goose").write_text("import example;\nfn main() { print(example::value()); }\n")
    # Route the two public URLs to real local Git repositories for this fixture.
    settings = dict(env, GIT_CONFIG_COUNT="2", GIT_ALLOW_PROTOCOL="file", SUNBIT_HOME=str(root / "cache"),
                    GIT_CONFIG_KEY_0=f"url.{served.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0="https://example.org/index.git",
                    GIT_CONFIG_KEY_1=f"url.{source.as_uri()}.insteadOf", GIT_CONFIG_VALUE_1=release["url"])
    def consume(*args, offline=False):
        return subprocess.run([bit, *args], cwd=client, env={**settings, "GIT_ALLOW_PROTOCOL": "" if offline else "file"},
                              capture_output=True, timeout=90)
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
    grant("example", bob)
    tip = commit(admin)
    assert check(repo, tip, base, public=True) == (3, 0)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    base = tip
    withdraw(alice)
    denied(base, "not authorized")
    assert check(repo, withdraw(bob), base, public=True) == (3, 1)
    git("push", "-q", str(served), "HEAD:refs/heads/main")
    result = consume("run", "--locked", "--offline", offline=True)
    assert result.returncode == 0 and result.stdout.splitlines() == [b"17"], result
    binary = client / ("locked-example" + bit.suffix)
    consume("build", "--locked", "--offline", "-o", binary, offline=True).check_returncode()
    assert subprocess.check_output([binary], cwd=client, timeout=30).splitlines() == [b"17"]
    assert (client / "bit.lock").read_bytes() == locked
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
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
                exercise(Path(tmp).resolve(), args.exe.resolve(), index_format, scripts, check)
    print("Signed SHA-1 and SHA-256 indexes: unauthorized push refused; ^1.0.0 selected 1.2.0; "
          "withdrawn lock rebuilt to print 17; failed update preserved it; fresh lock selected 1.1.0.")
