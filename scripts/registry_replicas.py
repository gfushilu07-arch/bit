"""Audit local read-only index replicas. Only --sync advances their main branches."""
import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from accept_registry import endpoint
from check_registry import git, snapshot
from registry_proposal import MAIN
from verify_registry_restore import check_age, checkpoint_options, inspect_mirror, isolate, require_main, verify_index


def previous_confirmations(args, history):
    # A previous report is display data only. Never use it to authorize a ref update.
    if not args.previous:
        return {}
    report = json.loads(args.previous.read_bytes())
    if (not isinstance(report, dict) or report.get("format") != 1 or report.get("origin") != args.origin
            or report.get("root") != args.root or not isinstance(report.get("replicas"), list)):
        raise ValueError("expected an earlier report for this index")
    previous = {}
    for row in report["replicas"]:
        if not isinstance(row, dict):
            raise ValueError("invalid prior replica report")
        when, head = row.get("lastConfirmedAt"), row.get("lastConfirmedHead")
        if type(when) is int and 0 < when <= time.time() and head in history and isinstance(row.get("url"), str):
            previous[row["url"]] = (when, head)
    return previous


def export_main(index, head, bundle):
    # Keep unrelated refs, local config, hooks and signing identities out of the archive.
    git(index, "bundle", "create", bundle, MAIN)
    if git(index, "bundle", "list-heads", bundle).splitlines() != [f"{head} {MAIN}".encode()]:
        raise ValueError("index changed during export, confirm main again")


def replica_tip(repo, fmt):
    if inspect_mirror(repo) != fmt:
        raise ValueError("object format differs from the index")
    if git(repo, "symbolic-ref", "--no-recurse", "HEAD").strip() != MAIN.encode():
        raise ValueError("expected HEAD on main")
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname) %(symref)").splitlines()
    if not refs:
        return None
    if len(refs) != 1 or len(refs[0].split()) != 2 or refs[0].split()[0] != MAIN.encode():
        raise ValueError("expected only a direct main branch")
    return refs[0].split()[1].decode("ascii")


def audit(args, repo, row, fmt, history, withdrawals, bundle):
    tip = replica_tip(repo, fmt)
    row["head"] = tip
    if tip is not None and tip not in history:
        row["state"] = "diverged"
        return
    if tip != args.head and args.sync:
        # Unbundle imports objects without modifying any refs or contacting a remote.
        git(repo, "bundle", "unbundle", bundle)
        check_age(args.confirmed_at, args.max_age)
        require_main(args.index, args.head)
        git(repo, "update-ref", "--no-deref", MAIN, args.head, tip or "0" * len(args.head))
        row["updated"] = True
        tip = row["head"] = replica_tip(repo, fmt)
        if tip != args.head:
            raise ValueError("replica main changed during synchronization")
    now = int(time.time())
    if not tip:
        row["state"] = "missing"
        return
    if tip == args.head:
        row.update(state="current", lastConfirmedAt=now, lastConfirmedHead=tip,
                   lagSeconds=0, commitsBehind=0, missingWithdrawals=[])
        return
    # Estimate the age of the oldest unreplicated change, not the time
    # since the last commit to an otherwise idle index.
    pos = history.index(tip) + 1
    first = int(git(args.index, "show", "-s", "--format=%ct", history[pos]))
    visible = snapshot(repo, tip)[1]
    row.update(state="behind", commitsBehind=len(history) - pos, lagSeconds=max(0, now - first),
               missingWithdrawals=[f"{n}@{v}" for n, v in sorted(withdrawals - visible)])


def run(args):
    sites = [(url, Path(path).resolve()) for url, path in args.replica]
    urls, paths = {args.origin}, {args.index.resolve()}
    endpoint(args.origin)
    for url, repo in sites:
        endpoint(url)
        if url in urls or repo in paths:
            raise ValueError("origin and replica URLs and directories must all be distinct")
        urls.add(url)
        paths.add(repo)
    check_age(args.confirmed_at, args.max_age)
    fmt, history, releases, withdrawals = verify_index(args.index, args.root, args.head, metadata_only=True)
    previous = previous_confirmations(args, history)
    rows, current = [], []
    with TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "index.bundle"
        if args.sync or args.backup:
            export_main(args.index, args.head, bundle)
            check_age(args.confirmed_at, args.max_age)
        if args.backup:
            with bundle.open("rb") as src, args.backup.open("xb") as dst:
                try:
                    shutil.copyfileobj(src, dst)
                    dst.flush()
                except BaseException:
                    dst.close()
                    args.backup.unlink(missing_ok=True)
                    raise
        for url, repo in sites:
            when, head = previous.get(url, (None, None))
            row = dict(url=url, state="unavailable", head=None, updated=False, lagSeconds=None,
                       commitsBehind=None, missingWithdrawals=None, lastConfirmedAt=when, lastConfirmedHead=head)
            try:
                audit(args, repo, row, fmt, history, withdrawals, bundle)
            except (OSError, ValueError) as error:
                row["error"] = str(error)
            rows.append(row)
            if row["state"] == "current":
                current.extend(["--to", url])
    check_age(args.confirmed_at, args.max_age)
    require_main(args.index, args.head)
    command = ["bit", "registry", "mirror", "set", "--kind", "index", "--from", args.origin,
               *current, "--allow-origin"] if current else None
    print(json.dumps(dict(format=1, origin=args.origin, root=args.root, head=args.head, objectFormat=fmt,
                          confirmedAt=args.confirmed_at, checkedAt=int(time.time()), maxAge=args.max_age,
                          releases=len(releases), withdrawals=len(withdrawals), sources="not-checked",
                          replicas=rows, mirrorCommand=command), sort_keys=True))
    return 0 if all(r["state"] == "current" for r in rows) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True, help="local bare copy of the canonical index")
    parser.add_argument("--origin", required=True, help="canonical HTTPS URL (label only)")
    parser.add_argument("--root", required=True, help="independently trusted initial commit")
    parser.add_argument("--head", required=True, help="externally confirmed main commit")
    checkpoint_options(parser, required=True)
    parser.add_argument("--replica", action="append", nargs=2, required=True, metavar=("URL", "BARE_REPO"))
    parser.add_argument("--previous", type=Path, help="carry forward last confirmations from a prior report")
    parser.add_argument("--sync", action="store_true", help="initialize or fast-forward local replica branches")
    parser.add_argument("--backup", type=Path, help="write main to a new self-contained Git bundle")
    isolate()
    try:
        sys.exit(run(parser.parse_args()))
    except (OSError, ValueError) as error:
        sys.exit(f"registry replicas: {error}")
