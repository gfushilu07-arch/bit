"""Shared Git snapshot checks and the JSON-line helper for bit publish/yank."""
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_registry import check, git, public_sources, publisher_policy, snapshot

REF = "refs/heads/proposal"
MAIN = "refs/heads/main"


def request(**fields):
    print(json.dumps(fields), flush=True)
    reply = json.loads(sys.stdin.buffer.readline())
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply


def remote(repo, url, *args):
    # A proposal needs the canonical public origin, including for users with
    # private Git rewrites or mirror settings. Never relay transport messages.
    if git(repo, "ls-remote", "--get-url", "--", url).decode().rstrip("\r\n") != url:
        raise ValueError("Git insteadOf changes the public URL")
    try:
        return git(repo, "-c", "fetch.fsckObjects=true", "-c", "credential.helper=",
                   "-c", "core.askPass=", "-c", "http.extraHeader=", "-c", "http.followRedirects=false",
                   "-c", f"http.{url}.followRedirects=false", *args)
    except ValueError:
        raise ValueError("public Git request failed. Check main, the source commit and HTTPS access") from None


def tip(repo, url):
    # Git also returns suffix matches such as archive/refs/heads/main.
    lines = remote(repo, url, "ls-remote", "--refs", "--", url, MAIN).splitlines()
    matches = [oid for oid, _, ref in (row.partition(b"\t") for row in lines) if ref == MAIN.encode()]
    if len(matches) != 1 or not re.fullmatch(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?", matches[0]):
        raise ValueError("expected a public index with refs/heads/main")
    return matches[0].decode("ascii")


def fetch(repo, url, oid, index=False, depth=1):
    fmt = "sha1" if len(oid) == 40 else "sha256"
    repo.mkdir()
    git(repo, "init", "-q", "--bare", "--template=", "--object-format=" + fmt)
    limit = [f"--depth={depth}"] if depth else []
    remote(repo, url, "fetch", "-q", "--no-tags", "--no-recurse-submodules", *limit, "--", url,
           MAIN + ":" + MAIN if index else oid)
    if index and git(repo, "rev-parse", MAIN).decode().strip() != oid:
        raise ValueError("index main changed during preflight. Retry")
    if git(repo, "cat-file", "-t", oid).strip() != b"commit":
        raise ValueError("expected a Git commit")
    return fmt


def signing_options(policy):
    # Dry-run only examines the public companion. Let Git/OpenSSH enforce
    # principals, namespaces and validity windows on the actual signature.
    try:
        settings = git(".", "config", "--null", "--get-regexp", r"^user\.(name|email|signingkey)$")
        config = dict(row.split("\n", 1) for row in settings.decode().split("\0") if row)
        key = config["user.signingkey"]
    except (KeyError, ValueError):
        raise ValueError("configure Git user.signingKey for this publisher") from None
    if key.startswith("key::"):
        public = key[5:]
    else:
        path = Path(key).expanduser().absolute()
        key = str(path)
        pub = path if path.suffix == ".pub" else Path(key + ".pub")
        if not pub.is_file():
            raise ValueError("expected the SSH public key (.pub) for user.signingKey")
        public = pub.read_text(encoding="utf-8")
    pair = public.split()[:2]
    if len(pair) == 2:
        for line in policy.decode().splitlines():
            fields = shlex.split(line, comments=True)
            if fields[1:3] == pair or fields[2:4] == pair:
                # Preserve repository-local attribution when commit-tree runs
                # in the isolated index. Never copy the whole author config.
                config["user.signingkey"] = key
                return [arg for k, v in config.items() for arg in ("-c", f"{k}={v}")]
    raise ValueError("publisher key not authorized by the current index")


def reject_pointers(repo, blobs):
    # Git LFS v1 pointers are smaller than 1 KiB. One batch per group avoids
    # spawning Git per file or reading entire binary assets into memory.
    for start in range(0, len(blobs), 512):
        group = blobs[start:start + 512]
        r = subprocess.run(["git", "--no-replace-objects", "-C", repo, "cat-file", "--batch"],
                           input=b"".join(blob + b"\n" for blob in group), capture_output=True)
        if r.returncode:
            raise ValueError("cannot inspect committed blobs")
        data = BytesIO(r.stdout)
        for blob in group:
            header = data.readline()
            if not header.startswith(blob + b" blob "):
                raise ValueError("incomplete committed blob")
            size = int(header.split()[-1])
            content = data.read(size)
            if len(content) != size or data.read(1) != b"\n":
                raise ValueError("truncated committed blob")
            if content.startswith((b"version https://git-lfs.github.com/spec/",
                                   b"version https://hawser.github.com/spec/")):
                raise ValueError("public packages cannot depend on Git LFS pointers")


def source_files(repo, oid, name):
    """Verify committed layout without checking out files or running filters."""
    entry = name + ".goose"
    wanted = {entry, name + ".build", "bit.project"}
    small, sidecars, files = set(), [], {}
    for row in git(repo, "ls-tree", "-rlz", oid).split(b"\0"):
        if not row:
            continue
        meta, path = row.split(b"\t", 1)
        mode, kind, blob, size = meta.split()
        if mode == b"160000":
            raise ValueError("public packages cannot depend on Git submodules")
        if int(size) < 1024:
            small.add(blob)
        filename = os.fsdecode(path)
        if path.endswith(b".build"):
            sidecars.append(filename)
        if filename in wanted:
            if mode not in (b"100644", b"100755") or kind != b"blob":
                raise ValueError(f"expected a regular file for {filename}")
            files[filename] = blob.decode()
    reject_pointers(repo, sorted(small))
    if entry not in files:
        raise ValueError(f"missing root entry {entry}")
    return files, sidecars


def inspect_source(repo, oid, name):
    files, sidecars = source_files(repo, oid, name)
    root = repo.parent / "inspect"
    root.mkdir()
    for filename, blob in files.items():
        (root / filename).write_bytes(git(repo, "cat-file", "blob", blob))
    hints = request(inspect=str(root))
    hints["sidecars"] = sidecars
    hints["notice"] = ("Only committed files inspected. Local edits ignored. "
                       "Source is fetchable. Platform libraries, builds and tests were not run.")
    return hints


def prepare(repo, signing, review, output):
    base = review["base"]
    path = review["path"]
    record = repo.parent / "record.json"
    record.write_bytes((json.dumps(review["record"], indent=2) + "\n").encode())
    blob = git(repo, "hash-object", "-w", "--no-filters", record).decode().strip()
    git(repo, "read-tree", base)
    git(repo, "update-index", "--add", "--cacheinfo", "100644," + blob + "," + path)
    tree = git(repo, "write-tree").decode().strip()
    if tip(repo, review["index"]) != base:
        raise ValueError("index main changed. Retry against the new grant")
    if not shutil.which("ssh-keygen"):
        raise ValueError("ssh-keygen is required for signing")
    try:
        head = git(repo, "-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen",
                   *signing, "commit-tree", tree, "-p", base, "-S",
                   "-m", f"Add {path}").decode().strip()
    except ValueError:
        raise ValueError("SSH signing failed. Check Git identity, signing key and agent") from None
    check(repo, head, base, public=True)
    git(repo, "update-ref", REF, head)
    review.update(proposal=head, ref=REF)
    with TemporaryDirectory(dir=output.parent, prefix=".bit-proposal-") as directory:
        stage = Path(directory)
        bundle = stage / "proposal.bundle"
        git(repo, "bundle", "create", bundle, REF, "^" + base)
        git(repo, "bundle", "verify", bundle)
        preview = stage / "review.json"
        preview.write_bytes((json.dumps(review, indent=2) + "\n").encode())
        # Confirm that bit is still waiting before publishing any output.
        if not request(ready=True).get("ok"):
            raise ValueError("proposal cancelled")
        output.mkdir()
        try:
            preview.rename(output / preview.name)
            bundle.rename(output / bundle.name)
        except BaseException:
            (output / preview.name).unlink(missing_ok=True)
            output.rmdir()
            raise


def isolate_git():
    # In particular, an invocation from a Git hook must not redirect Git's
    # temporary index, object database or refs to the author's repository.
    for var in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_SHALLOW_FILE", "GIT_NAMESPACE", "GIT_QUARANTINE_PATH",
                "GIT_CONFIG", "GIT_ASKPASS", "SSH_ASKPASS"):
        os.environ.pop(var, None)
    os.environ.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https")


def propose(verb, name, version, index, source, oid, destination):
    output = Path(destination).absolute() if destination else None
    if output and (os.path.lexists(output) or not output.parent.is_dir()):
        raise ValueError("--prepare requires a new directory inside an existing directory")
    isolate_git()
    with TemporaryDirectory(prefix="sunbit-proposal-") as tmp:
        root = Path(tmp).resolve()
        repo = root / "index"
        os.environ["GIT_CEILING_DIRECTORIES"] = str(root.parent)
        base = tip(root, index)
        fetch(repo, index, base, index=True)
        releases, withdrawals = snapshot(repo, base)
        public_sources(releases)
        identity = name, version
        if identity in withdrawals:
            raise ValueError("release already withdrawn")
        if verb == "publish" and identity in releases:
            raise ValueError("release already exists")
        if verb == "yank" and identity not in releases:
            raise ValueError("release does not exist")
        signing = signing_options(publisher_policy(repo, base, name))
        record = dict(name=name, version=version)
        review = dict(action=verb, index=index, base=base, record=record, proposal=None)
        if verb == "publish":
            fmt = fetch(root / "source", source, oid)
            review["requirements"] = inspect_source(root / "source", oid, name)
            record.update(url=source, objectFormat=fmt, commit=oid)
            folder = "packages"
        else:
            source, _, oid = releases[identity]
            folder = "yanked"
        review.update(path=f"{folder}/{name}/{version}.json", source=source, sourceCommit=oid)
        if output:
            prepare(repo, signing, review, output)
        return review


if __name__ == "__main__":
    try:
        result = propose(*sys.argv[1:])
        print(json.dumps({"report": json.dumps(result, indent=2)}))
    except (ValueError, OSError, EOFError) as exc:
        print(f"registry proposal: {exc}", file=sys.stderr)
        sys.exit(1)
