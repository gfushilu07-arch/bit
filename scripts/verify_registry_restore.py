"""Verify a restored public index offline. By default also verify all local source mirrors."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_registry import NAME, check_transition, git, public_sources, publisher_policy, snapshot


def isolate():
    # Do not inherit a caller's repository, alternate object stores or network transports.
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="",
                      GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")


def checkpoint_options(parser, required):
    parser.add_argument("--confirmed-at", type=int, required=required, help="external main confirmation, Unix seconds")
    parser.add_argument("--max-age", type=int, required=required, help="operator's confirmation lifetime in seconds")


def check_age(confirmed, lifetime):
    if confirmed is None or lifetime is None or lifetime <= 0:
        raise ValueError("supply --confirmed-at and positive --max-age for index-only verification")
    if not confirmed <= int(time.time()) < confirmed + lifetime:
        raise ValueError("expired or future index confirmation")


def inspect_mirror(repo):
    actual = git(repo, "rev-parse", "--absolute-git-dir").rstrip(b"\r\n")
    if (git(repo, "rev-parse", "--is-bare-repository").strip() != b"true"
            or Path(os.fsdecode(actual)).resolve() != repo.resolve()):
        raise ValueError(f"expected a restored bare repository: {repo}")
    if (git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false"
            or (repo / "info/grafts").exists()
            or (repo / "objects/info/alternates").exists()
            or any((repo / "objects/pack").glob("*.promisor"))):
        raise ValueError(f"restore must have its own complete object database: {repo}")
    git(repo, "fsck", "--full", "--strict", "--no-reflogs")
    return git(repo, "rev-parse", "--show-object-format").decode().strip()


def index_inventory(repo):
    # A healthy Git database can still contain unrelated package objects.
    # Require a dedicated, main-only store for replicas and official restores.
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname) %(symref)").splitlines()
    tip = None
    if refs:
        fields = refs[0].split()
        if len(refs) != 1 or len(fields) != 2 or fields[0] != b"refs/heads/main":
            raise ValueError("expected only a direct main branch")
        tip = fields[1].decode("ascii")
    expected = set(git(repo, "rev-list", "--objects", "--no-object-names", tip).splitlines()) if tip else set()
    actual = git(repo, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").splitlines()
    if set(actual) != expected:
        raise ValueError("index object inventory differs from main")
    return tip


def head_on_main(repo):
    result = subprocess.run(["git", "--no-replace-objects", "-C", repo, "symbolic-ref",
                             "--no-recurse", "HEAD"], capture_output=True)
    if result.returncode == 129:
        # Git 2.34 follows symref chains and has no --no-recurse. These
        # repositories are bare. Require a direct files-backend HEAD too.
        path = repo / "HEAD"
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as f:
            if f.read(64) not in (b"ref: refs/heads/main\n", b"ref: refs/heads/main\r\n"):
                return False
        return git(repo, "symbolic-ref", "HEAD").strip() == b"refs/heads/main"
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "cannot read HEAD")
    return result.stdout.strip() == b"refs/heads/main"


def require_main(index, head):
    tip = git(index, "show-ref", "--verify", "--hash", "refs/heads/main").decode().strip()
    if not head_on_main(index) or tip != head:
        raise ValueError(f"expected HEAD on main at recorded checkpoint {head}, found main at {tip}")


def verify_index(index, root, head, *, metadata_only):
    fmt = inspect_mirror(index)
    require_main(index, head)

    # Compare full IDs with the external recovery record. A valid, older
    # branch could otherwise silently undo a withdrawal or an admin change.
    history = git(index, "rev-list", "--first-parent", "--reverse", head).decode().splitlines()
    if not history or history[0] != root:
        raise ValueError(f"history does not start at trusted root {root}")
    if not publisher_policy(index, root, "_registry").strip():
        raise ValueError("empty initial administrator policy")
    if metadata_only:
        # Public submissions can only change policies, releases and withdrawals.
        # Apply the same scope to the independently provisioned starting tree.
        for path in git(index, "ls-tree", "-r", "-z", "--name-only", root).split(b"\0"):
            if not path or path == b"registry.json" or path.startswith((b"packages/", b"yanked/")):
                continue
            if path.startswith(b"publishers/") and path.endswith(b".allowed"):
                name = path[len(b"publishers/"):-len(b".allowed")].decode("ascii")
                if name == "_registry" or (NAME.fullmatch(name) and publisher_policy(index, root, name).strip()):
                    continue
            raise ValueError(f"non-index path in trusted root: {path!r}")
    previous = snapshot(index, root)
    for base, successor in zip(history, history[1:]):
        # Validate each snapshot once, retaining just the adjacent pair.
        current = snapshot(index, successor)
        check_transition(index, base, successor, previous, current, public=True)
        previous = current
    releases, withdrawals = previous
    if metadata_only:
        public_sources(releases)
    require_main(index, head)
    return fmt, history, releases, withdrawals


def verify(index, root, head, sources, *, index_only=False, confirmed=None, lifetime=None):
    if index_only:
        check_age(confirmed, lifetime)
    _, history, releases, withdrawals = verify_index(index, root, head, metadata_only=index_only)
    summary = (f"Verified main {head} from {root}, {len(history) - 1} signed changes, "
               f"{len(releases)} releases ({len(withdrawals)} withdrawn)")
    if index_only:
        if index_inventory(index) != head:
            raise ValueError("index changed during verification")
        check_age(confirmed, lifetime)
        print(f"{summary}, index only, sources NOT verified")
        return
    formats = {}
    verified = set()
    for (name, version), (url, fmt, oid) in sorted(releases.items()):
        if url not in sources:
            raise ValueError(f"{name}@{version}: no local mirror for {url}")
        repo = sources[url]
        if repo not in formats:
            formats[repo] = inspect_mirror(repo)
        if formats[repo] != fmt:
            raise ValueError(f"{name}@{version}: expected {fmt} source repository for {url}")
        if (repo, oid) in verified:
            continue
        # Dangling objects may disappear at the next collection. Include
        # withdrawn releases because consumers can still have their locks.
        try:
            if (git(repo, "cat-file", "-t", oid).strip() != b"commit"
                    or not git(repo, "for-each-ref", "--count=1", "--format=%(refname)",
                               f"--contains={oid}", "refs/heads", "refs/tags").strip()):
                raise ValueError("not a commit retained by a branch or tag")
        except ValueError as error:
            raise ValueError(f"{name}@{version}: missing or unretained source {oid} in {repo}: {error}") from error
        verified.add((repo, oid))
    print(f"{summary}, {len(verified)} source commits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--root", required=True, help="independently recorded initial index commit")
    parser.add_argument("--head", required=True, help="last acknowledged main commit at backup time")
    parser.add_argument("--source", nargs=2, action="append", default=[], metavar=("URL", "BARE_REPO"),
                        help="repeat for each exact source URL in the index")
    parser.add_argument("--index-only", action="store_true", help="check metadata only, requires a fresh external checkpoint")
    checkpoint_options(parser, required=False)
    args = parser.parse_args()
    if args.index_only and args.source:
        parser.error("--index-only cannot be combined with --source")
    if not args.index_only and (args.confirmed_at is not None or args.max_age is not None):
        parser.error("--confirmed-at and --max-age require --index-only")
    mirrors = {url: Path(path) for url, path in args.source}
    if len(mirrors) != len(args.source):
        parser.error("duplicate source URL")
    isolate()
    try:
        verify(args.index, args.root, args.head, mirrors, index_only=args.index_only,
               confirmed=args.confirmed_at, lifetime=args.max_age)
    except (ValueError, OSError) as error:
        sys.exit(f"registry restore: {error}")
