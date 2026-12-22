"""Validate a bit lang Git registry and optionally authorize a signed public submission."""
import argparse
from contextlib import contextmanager
import json
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

NAME = re.compile(r"[a-z][a-z0-9_]*")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
# Import names follow the compiler lexer. The registry suite checks this table.
RESERVED = set((
    "import namespace struct enum type fn thread_fn export simd recursive let var extern const "
    "pad reusable if else while for in loop block guard match defer return break continue as true "
    "false null self bool varint i8 i16 i32 i64 u8 u16 u32 u64 f32 f64 "
).split())


def git(repo, *args, data=None):
    result = subprocess.run(["git", "--no-replace-objects", "-C", repo, *args], input=data, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Git command failed")
    return result.stdout


def object_fields(data, path, fields):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj
    try:
        record = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        if not isinstance(record, dict) or set(record) != set(fields):
            raise ValueError("missing or unexpected keys")
        return record
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{path}: {error}") from error


def source_url(url):
    if not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        return False
    protocol, sep, location = url.partition("://")
    if not sep or not location or protocol not in ("file", "http", "https", "ssh", "git"):
        return False
    authority = re.split(r"[/#?]", location, maxsplit=1)[0]
    user, at, _ = authority.rpartition("@")
    return not at or (protocol == "ssh" and ":" not in user)


@contextmanager
def batch_blobs(repo):
    # Issue one request at a time so neither pipe needs to hold the whole index.
    cmd = ["git", "--no-replace-objects", "-C", repo, "cat-file", "--batch"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def read(oid):
            prefix = oid.encode("ascii") + b" blob "
            proc.stdin.write(oid.encode("ascii") + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline(128)
            if not header.startswith(prefix) or not header.endswith(b"\n") or not header[len(prefix):-1].isdigit():
                raise ValueError(f"cannot read registry blob {oid}")
            size = int(header[len(prefix):-1])
            body = proc.stdout.read(size)
            if len(body) != size or proc.stdout.read(1) != b"\n":
                raise ValueError(f"truncated registry blob {oid}")
            return body

        try:
            yield read
            proc.stdin.close()
            if proc.wait():
                raise ValueError("cannot read registry objects")
        finally:
            if proc.poll() is None:
                proc.kill()


def snapshot(repo, ref):
    oid = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    listing = git(repo, "ls-tree", "-r", "-t", "-z", oid)
    with batch_blobs(repo) as read_blob:
        return decode_snapshot(listing, read_blob)


def decode_snapshot(listing, read_blob):
    releases, withdrawals = {}, set()
    has_format = False
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        metadata, raw = entry.split(b"\t", 1)
        top = raw.split(b"/", 1)[0].lower()
        if top not in (b"registry.json", b"packages", b"yanked"):
            continue  # Maintainer files, such as review workflows, are outside the index.
        path = raw.decode("utf-8")
        parts = path.split("/")
        if parts[0] != top.decode():
            raise ValueError(f"noncanonical registry path: {path}")
        mode, kind, blob = metadata.decode("ascii").split()
        if kind == "tree":
            if (top == b"registry.json" or len(parts) > 2 or
                    (len(parts) == 2 and not NAME.fullmatch(parts[1]))):
                raise ValueError(f"unexpected registry directory: {path}")
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError(f"expected an ordinary file: {path}")
        if path == "registry.json":
            fmt = object_fields(read_blob(blob), path, ("format",))["format"]
            if type(fmt) is not int or fmt != 1:
                raise ValueError("unsupported registry format")
            has_format = True
            continue
        if len(parts) != 3 or parts[0] not in ("packages", "yanked") or not parts[2].endswith(".json"):
            raise ValueError(f"unexpected registry path: {path}")
        name, version = parts[1], parts[2][:-5]
        if not NAME.fullmatch(name) or name in RESERVED or not VERSION.fullmatch(version):
            raise ValueError(f"invalid registry package or version: {path}")
        release = parts[0] == "packages"
        fields = ("name", "version", "url", "objectFormat", "commit") if release else ("name", "version")
        record = object_fields(read_blob(blob), path, fields)
        if record["name"] != name or record["version"] != version:
            raise ValueError(f"record identity differs from path: {path}")
        key = (name, version)
        if release:
            url, fmt, commit = record["url"], record["objectFormat"], record["commit"]
            if (not source_url(url) or fmt not in ("sha1", "sha256") or not isinstance(commit, str) or
                    not re.fullmatch(r"[0-9a-f]{40}" if fmt == "sha1" else r"[0-9a-f]{64}", commit)):
                raise ValueError(f"invalid release source: {path}")
            releases[key] = (url, fmt, commit)
        else:
            withdrawals.add(key)
    if not has_format:
        raise ValueError("missing registry.json")
    for name, version in sorted(withdrawals - releases.keys()):
        raise ValueError(f"withdrawal has no release: {name}@{version}")
    return releases, withdrawals


def public_sources(releases):
    for url, _, _ in releases.values():
        try:
            parsed = urlsplit(url)
            # urllib validates an explicit port only when this property is read.
            _ = parsed.port
        except ValueError as error:
            raise ValueError("invalid public HTTPS Git URL") from error
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or any(c in url for c in "?#\\")):
            raise ValueError("public package source requires a credential-free HTTPS Git URL")


def publisher_policy(repo, base, authority):
    policy = f"publishers/{authority}.allowed"
    tree = git(repo, "ls-tree", "-z", base, "--", policy)
    if not tree.startswith(b"100644 blob "):
        raise ValueError(f"missing trusted publisher policy for {authority}")
    return git(repo, "cat-file", "blob", f"{base}:{policy}")


def authorize_public(repo, base, head, releases):
    # Bind the complete proposed tree to a signed, single-parent commit on
    # the trusted tip. Author strings, branch names and PR descriptions carry
    # no publication authority.
    parents = git(repo, "rev-list", "--parents", "-n1", head).decode().split()
    if parents != [head, base]:
        raise ValueError("public submissions must be one signed commit based on the current index tip")
    headers = git(repo, "cat-file", "commit", head).split(b"\n\n", 1)[0].splitlines()
    signatures = [line.split(b" ", 1) for line in headers if line.startswith((b"gpgsig ", b"gpgsig-sha256 "))]
    if (not signatures or len({key for key, _ in signatures}) != len(signatures)
            or any(value != b"-----BEGIN SSH SIGNATURE-----" for _, value in signatures)):
        raise ValueError("public submission needs an SSH-signed commit")
    public_sources(releases)
    paths = git(repo, "diff", "--name-only", "--no-renames", "-z", base, head).decode().split("\0")
    authorities = set()
    for path in filter(None, paths):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] in ("packages", "yanked"):
            authorities.add(parts[1])
        elif len(parts) == 2 and parts[0] == "publishers" and parts[1].endswith(".allowed"):
            name = parts[1][:-8]
            if name != "_registry" and (not NAME.fullmatch(name) or name in RESERVED):
                raise ValueError(f"invalid publisher policy path: {path}")
            row = git(repo, "ls-tree", "-z", head, "--", path)
            if row or name == "_registry":
                if not row.startswith(b"100644 blob ") or not git(repo, "cat-file", "blob", f"{head}:{path}").strip():
                    raise ValueError(f"expected a nonempty regular signer policy: {path}")
            authorities.add("_registry")
        else:
            raise ValueError(f"public submission cannot change {path}")
    if not authorities or ("_registry" in authorities and len(authorities) != 1):
        raise ValueError("separate publisher grants from release submissions")
    for authority in sorted(authorities):
        signers = publisher_policy(repo, base, authority)
        with TemporaryDirectory() as directory:
            trusted = Path(directory) / "allowed_signers"
            trusted.write_bytes(signers)
            try:
                git(repo, "-c", "gpg.format=ssh", "-c", "gpg.ssh.program=ssh-keygen",
                    "-c", f"gpg.ssh.allowedSignersFile={trusted}", "-c", "gpg.minTrustLevel=fully",
                    "verify-commit", head)
            except ValueError as error:
                raise ValueError(f"signature not authorized for {authority}") from error


def check_transition(repo, base, head, previous, current, *, public):
    before, yanked = previous
    releases, withdrawals = current
    for (name, version), identity in before.items():
        if releases.get((name, version)) != identity:
            raise ValueError(f"immutable release removed or retargeted: {name}@{version}")
    for name, version in sorted(yanked - withdrawals):
        raise ValueError(f"withdrawal removed: {name}@{version}")
    if public:
        authorize_public(repo, base, head, releases)


def check(repo, head, base=None, public=False):
    if public and not base:
        raise ValueError("public review requires the trusted base revision")
    head = git(repo, "rev-parse", "--verify", "--end-of-options", head + "^{commit}").decode().strip()
    releases, withdrawals = snapshot(repo, head)
    if base is not None:
        base = git(repo, "rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
        check_transition(repo, base, head, snapshot(repo, base), (releases, withdrawals), public=public)
    return len(releases), len(withdrawals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--head", default="HEAD", help="proposed Git revision")
    parser.add_argument("--base", help="trusted revision containing previously published releases")
    parser.add_argument("--public", action="store_true", help="verify publisher authority against the trusted base")
    args = parser.parse_args()
    try:
        count, withdrawn = check(args.repo, args.head, args.base, args.public)
    except (ValueError, OSError) as exc:
        print(f"registry check: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"Verified {count} release(s), {withdrawn} withdrawn")
