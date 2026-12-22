"""Review a signed bit lang index bundle. Only --apply OID may advance main."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_registry import check, git
from registry_proposal import MAIN, REF, fetch, isolate_git, source_files, tip

OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def endpoint(url):
    # Same unambiguous HTTPS spelling as the author's bit publish command.
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    port = parsed.port
    if (not re.fullmatch(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?/[a-zA-Z0-9._~/-]+", url)
            or len(host) > 253 or "." not in host or not host.split(".")[-1][:1].isalpha()
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in host.split("."))
            or port == 443 or any(s in ("", ".", "..") for s in parsed.path[1:].split("/"))):
        raise ValueError("expected a canonical public HTTPS repository URL")


def bundle_head(bundle, base):
    # Restrict the envelope to the incremental bundle emitted by bit.
    # Git verifies the prerequisite, pack and object identities separately.
    with bundle.open("rb") as stream:
        signature = stream.readline(64)
        if signature == b"# v3 git bundle\n":
            fmt = b"sha1" if len(base) == 40 else b"sha256"
            if stream.readline(64) != b"@object-format=" + fmt + b"\n":
                raise ValueError("unexpected bundle object format")
        elif signature != b"# v2 git bundle\n" or len(base) != 40:
            raise ValueError("unsupported proposal bundle")
        prereq = stream.readline(65536)
        if not prereq.startswith(b"-" + base.encode() + b" ") or not prereq.endswith(b"\n"):
            raise ValueError("proposal must require the trusted base")
        fields = stream.readline(256).decode("ascii").split()
        if (len(fields) != 2 or fields[1] != REF or not OID.fullmatch(fields[0])
                or len(fields[0]) != len(base) or stream.readline(2) != b"\n"):
            raise ValueError(f"expected one proposal ref {REF}")
        return fields[0]


def change(repo, base, head, policy):
    if git(repo, "cat-file", "-t", head).strip() != b"commit":
        raise ValueError("proposal ref must name a commit")
    check(repo, head, base, public=True)
    # The shared verifier also supports bulk updates on self-managed servers.
    # This writer accepts exactly one ordinary file, including for grants.
    rows = git(repo, "diff-tree", "-r", "--no-renames", "--no-abbrev", "--raw", "-z", base, head).split(b"\0")
    if len(rows) != 3:
        raise ValueError("expected exactly one index change")
    meta, raw, _ = rows
    path = raw.decode()
    _, mode, _, blob, status = meta.decode().split()
    grant = path.startswith("publishers/")
    if policy != grant:
        raise ValueError("publisher policy changes require a separate --policy review")
    if not grant and status != "A":
        raise ValueError("release or withdrawal must add one new record")
    if status != "D" and mode != "100644":
        raise ValueError("expected a regular non-executable index record")
    # Reconstruct the complete tree to exclude extra empty directories too.
    git(repo, "read-tree", base)
    # --index-info handles a deletion (zero mode and object ID) in a bare
    # repository without a working tree, just as it handles an addition.
    git(repo, "update-index", "-z", "--index-info", data=f"{mode} {blob}\t{path}\0".encode())
    if git(repo, "write-tree") != git(repo, "rev-parse", head + "^{tree}"):
        raise ValueError("unexpected proposed tree")
    if grant:
        return dict(action="policy", path=path, policy=None if status == "D" else
                    git(repo, "cat-file", "blob", blob).decode())
    record = json.loads(git(repo, "cat-file", "blob", blob))
    action = "publish" if path.startswith("packages/") else "yank"
    if action == "publish":
        endpoint(record["url"])
    return dict(action=action, path=path, record=record)


def verify_source(root, record):
    # A separate disposable object store. Never check out or run package files.
    url, oid = record["url"], record["commit"]
    try:
        with TemporaryDirectory(dir=root, prefix="source-") as scratch:
            repo = Path(scratch) / "objects.git"
            fetch(repo, url, oid)
            source_files(repo, oid, record["name"])
    except ValueError as error:
        raise ValueError(f"cannot verify {record['name']} from {url} at {oid}: {error}") from error


def push(repo, index, base, head):
    # Inspect the effective push URL too. Never take a destination from the
    # submission. Only this command uses the operator's Git write identity.
    git(repo, "remote", "add", "public", index)
    if git(repo, "remote", "get-url", "--push", "--all", "public").decode().splitlines() != [index]:
        raise ValueError("Git changes the public index push destination")
    # change() verified that base is the sole parent of head. Bind this
    # fast-forward to that exact old ref in the push itself. A separate
    # ls-remote check would still race with deletion or rollback of main.
    try:
        git(repo, "-c", "http.followRedirects=false", "-c", f"http.{index}.followRedirects=false",
            "push", "--no-follow-tags", "--recurse-submodules=no", f"--force-with-lease={MAIN}:{base}",
            "public", f"{head}:{MAIN}")
    except ValueError:
        raise ValueError("index push not confirmed. Retry the same bundle and base to check main") from None


def accept(index, base, proposal, apply=None, policy=False):
    endpoint(index)
    if not OID.fullmatch(base):
        raise ValueError("expected the full trusted base commit")
    isolate_git()
    with TemporaryDirectory(prefix="sunbit-accept-") as tmp:
        root = Path(tmp).resolve()
        os.environ["GIT_CEILING_DIRECTORIES"] = str(root.parent)
        bundle = root / "proposal.bundle"
        shutil.copyfile(proposal, bundle)
        head = bundle_head(bundle, base)
        if apply is not None and apply != head:
            raise ValueError("--apply must match the exact reviewed proposal commit")
        current = tip(root, index)
        repo = root / "index.git"
        # The normal path needs only the tip. On a late retry the index may
        # have advanced again. Only the primary history can confirm acceptance.
        depth = 1 if current == base else 2 if current == head else None
        fetch(repo, index, current, index=True, depth=depth)
        if not depth and head.encode() not in git(repo, "rev-list", "--first-parent", MAIN).splitlines():
            raise ValueError("stale base or divergent main. Review the current tip and re-sign")
        git(repo, "bundle", "verify", bundle)
        git(repo, "bundle", "unbundle", bundle)
        result = change(repo, base, head, policy)
        if git(repo, "fsck", "--connectivity-only", "--unreachable", "--no-reflogs", current, head).strip():
            raise ValueError("unexpected objects outside the index history")
        result.update(index=index, base=base, proposal=head, main=current)
        if current != base:
            return dict(result, status="already-applied")
        if apply is None:
            return dict(result, status="reviewed")
        if result["action"] == "publish":
            verify_source(root, result["record"])
        push(repo, index, base, head)
        if tip(repo, index) != head:
            raise ValueError("index read-back differs from proposal. Check main before retrying")
        return dict(result, status="applied", main=head)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if hasattr(namespace, self.dest):
            raise argparse.ArgumentError(self, "specify this option only once")
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, argument_default=argparse.SUPPRESS)
    parser.add_argument("--index", action=Once, required=True, help="trusted public HTTPS index")
    parser.add_argument("--base", action=Once, required=True, help="independently confirmed original main commit")
    parser.add_argument("--bundle", action=Once, dest="proposal", metavar="FILE", required=True, type=Path,
                        help="incremental proposal.bundle")
    parser.add_argument("--apply", action=Once, metavar="OID", help="verify new source and push the reviewed commit")
    parser.add_argument("--policy", action=Once, nargs=0, help="review an administrator's grant change only")
    try:
        print(json.dumps(accept(**vars(parser.parse_args())), indent=2))
    except (ValueError, OSError) as error:
        sys.exit(f"index review: {error}")


if __name__ == "__main__":
    main()
