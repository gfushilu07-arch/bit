"""Check a restored bare public index and its local source mirrors without fetching."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_registry import check, git, snapshot


def inspect_mirror(repo):
    if git(repo, "rev-parse", "--is-bare-repository").strip() != b"true":
        raise ValueError(f"expected a restored bare repository: {repo}")
    if (git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false"
            or (repo / "objects/info/alternates").exists()
            or any((repo / "objects/pack").glob("*.promisor"))):
        raise ValueError(f"restore must have its own complete object database: {repo}")
    git(repo, "fsck", "--full", "--strict", "--no-reflogs")
    return git(repo, "rev-parse", "--show-object-format").decode().strip()


def verify(index, root, head, sources):
    inspect_mirror(index)
    tip = git(index, "rev-parse", "--verify", "refs/heads/main").decode().strip()
    if git(index, "symbolic-ref", "HEAD").strip() != b"refs/heads/main" or tip != head:
        raise ValueError(f"expected HEAD on main at recorded checkpoint {head}, found main at {tip}")

    # Compare full IDs with the external recovery record. A valid, older
    # branch could otherwise silently undo a withdrawal or an admin change.
    history = git(index, "rev-list", "--first-parent", "--reverse", tip).decode().splitlines()
    if not history or history[0] != root:
        raise ValueError(f"history does not start at trusted root {root}")
    if not git(index, "cat-file", "blob", f"{root}:publishers/_registry.allowed").strip():
        raise ValueError("empty initial administrator policy")
    for base, successor in zip(history, history[1:]):
        # The receive hook checks one transition using the previous policy.
        check(index, successor, base, public=True)

    releases, withdrawals = snapshot(index, tip)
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
    print(f"Verified main {tip} from {root}, {len(history) - 1} signed changes, "
          f"{len(releases)} releases ({len(withdrawals)} withdrawn), {len(verified)} source commits")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--root", required=True, help="independently recorded initial index commit")
    parser.add_argument("--head", required=True, help="last acknowledged main commit at backup time")
    parser.add_argument("--source", nargs=2, action="append", default=[], metavar=("URL", "BARE_REPO"),
                        help="repeat for each exact source URL in the index")
    args = parser.parse_args()
    mirrors = {url: Path(path) for url, path in args.source}
    if len(mirrors) != len(args.source):
        parser.error("duplicate source URL")
    # Do not inherit a caller's repository, alternate object stores or network transports.
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="",
                      GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        verify(args.index, args.root, args.head, mirrors)
    except (ValueError, OSError) as error:
        sys.exit(f"registry restore: {error}")
