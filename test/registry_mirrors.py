"""Compare canonical release identities over three disposable local Git transports."""
import argparse
import filecmp
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

if not __debug__:
    raise RuntimeError("registry mirror checks require Python assertions")

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test"), str(ROOT / "scripts")]
from check_registry import check
from packidx_cli import make_index, run
from pack_consumers import commands
from setup_pack_projects import setup


INDEX = "https://github.example.invalid/sunbit/sunbit-index.git"
SOURCE = "https://github.example.invalid/sunbit/packindex.git"
OTHER = "https://team.example.invalid/other-index.git"
FLAGS = ["--locked", "--offline"]
# Empty v2 index with a SHA-256 trailer. Keep the call unchanged across versions.
WIDTH_TEST = """import packindex;
fn main() {
    var data: u8[1096] = [0; 1096];
    data[0] = 0xff;
    data[1] = 0x74;
    data[2] = 0x4f;
    data[3] = 0x63;
    data[7] = 2;
    let index, ok = packindex::open(data, 32);
    assert(ok && index.width == 32);
}
"""


def git(repo, *args):
    return run(["git", "-c", "user.name=Sunbit", "-c", "user.email=test@sunbit.invalid", *args],
               cwd=repo, env=os.environ).stdout.decode().strip()


def commit(repo, message, key=None):
    git(repo, "add", ".")
    sign = ["-c", "gpg.format=ssh", "-c", f"user.signingkey={key}"] if key else []
    git(repo, *sign, "commit", "-qm", message, *(["-S"] if key else []))
    return git(repo, "rev-parse", "HEAD")


def record(index, version, oid):
    path = index / f"packages/packindex/{version}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = dict(name="packindex", version=version, url=SOURCE, objectFormat="sha1", commit=oid)
    path.write_bytes((json.dumps(data) + "\n").encode())


def publish(root, source):
    index = root / "sunbit-index"
    git(root, "init", "-q", "-b", "main", "--object-format=sha1", "--template=", index)
    (index / "registry.json").write_bytes(b'{"format":1}\n')
    (index / "publishers").mkdir()
    previous = None
    for name in ("_registry", "packindex"):
        key = root / name
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], cwd=root, env=os.environ)
        policy = index / "publishers" / (name + ".allowed")
        policy.write_bytes(b'publisher namespaces="git" ' + key.with_suffix(".pub").read_bytes())
        tip = commit(index, "Grant " + name, root / "_registry" if previous else None)
        if previous:
            check(index, tip, previous, public=True)
        previous = tip

    entry = source / "packindex.goose"
    original = entry.read_bytes()
    versions = {}
    # A deliberately incompatible release still compiles but drops SHA-256.
    guard = b"width != 20 && width != 32"
    assert original.count(guard) == 1
    for version in ("1.4.0", "1.4.2", "1.6.0"):
        code = original.replace(guard, b"width != 20") if version == "1.6.0" else original
        entry.write_bytes(code + f"\n// Fixture {version}\n".encode())
        versions[version] = commit(source, version)
        git(source, "tag", version)
        record(index, version, versions[version])
    tip = commit(index, "Publish packindex", root / "packindex")
    assert check(index, tip, previous, public=True) == (3, 0)
    return index, tip, versions


def replica(repo, dest):
    # Fetch complete independent objects. This hook denies client pushes,
    # even via file://. Publication and synchronization are separate tasks.
    git(repo, "clone", "-q", "--bare", "--no-local", "--template=", repo, dest)
    assert not (dest / "objects/info/alternates").exists()
    assert git(dest, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD")
    hook = dest / "hooks/pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\necho read-only-replica >&2\nexit 1\n")
    hook.chmod(0o755)
    refused = run(["git", "push", dest.as_uri(), "HEAD:refs/heads/probe"], cwd=repo, env=os.environ, code=1)
    assert b"read-only-replica" in refused.stderr and not git(dest, "branch", "--list", "probe")
    return dest


def settings(home, routes=None):
    # The URL rewrites are private to this subprocess. Only file transport
    # is enabled and offline replays remove all rewrites and transports.
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, SUNBIT_HOME=str(home), SUNBIT_CACHE_DIR=str(home / "cache"),
               GOOSE_HOME=str(home / "goose"), GIT_ALLOW_PROTOCOL="file" if routes else "")
    if routes:
        env["GIT_CONFIG_COUNT"] = str(len(routes))
        for i, (url, repo) in enumerate(routes.items()):
            env[f"GIT_CONFIG_KEY_{i}"] = f"url.{repo.as_uri()}.insteadOf"
            env[f"GIT_CONFIG_VALUE_{i}"] = url
    return env


def manifest(name, *, version="1.4.0", alias="community", index=INDEX, direct=None):
    fmt = 1 if direct else 3 if name == "tests" or version.startswith(("~", "^")) else 2
    text = f'format = {fmt};\nname = "{name}";\nentry = "main.goose";\n'
    if direct:
        return text + f'git = [["packindex", "{SOURCE}", "{direct}"]];\n'
    text += (f'registries = [["{alias}", "{index}"]];\n'
             f'releases = [["packindex", "{alias}", "{version}"]];\n')
    if name == "tests":
        text += 'test_packages = ["packindex"];\n'
    return text


def consumer(work, apps, name, config):
    project = work / name
    project.mkdir(parents=True)
    (project / "bit.project").write_bytes(config.encode())
    if name == "tests":
        (project / "main.goose").write_bytes(b"fn main() {}\n")
    else:
        app = "packstat" if name == "direct" else name
        shutil.copyfile(apps / app / "main.goose", project / "main.goose")
    if name in ("packstat", "tests"):
        (project / "tests").mkdir()
        (project / "tests/width_test.goose").write_bytes(WIDTH_TEST.encode())
    return project


def locked(bit, project, home, routes, expected):
    lock = project / "bit.lock"
    assert not lock.exists() and not home.exists()
    env = settings(home, routes)
    trace = home / "git-events.jsonl"
    run([bit, "lock"], cwd=project, env=dict(env, GIT_TRACE2_EVENT=str(trace)))
    # Equal lock bytes alone would also pass if every run used the primary.
    # Read upload-pack's argv after Git has applied URL rewriting.
    starts, served = {}, set()
    for line in trace.read_bytes().splitlines():
        event = json.loads(line)
        if event["event"] == "start":
            starts[event["sid"]] = event["argv"]
        elif event["event"] == "cmd_name" and event["name"] == "upload-pack":
            path = starts[event["sid"]][-1]
            if os.name == "nt" and path.startswith("/") and path[2:3] == ":":
                path = path[1:]
            served.add(Path(path).resolve(strict=True))
    assert served == set(routes.values()), (served, routes)
    markers = (home / "cache/pkg/locked").glob("*/*/url")
    assert sorted(p.read_text() for p in markers) == sorted(routes)
    data = lock.read_bytes()
    doc = json.loads(data)
    tests = project.name == "tests"
    if tests:
        assert doc["format"] == 3 and doc["testPackages"] == ["packindex"]
        assert doc["application"]["packages"] == [] and doc["application"]["roots"] == []
        doc = doc["tests"]
    assert doc["format"] == (2 if expected["kind"] == "release" else 1)
    assert doc["roots"] == ["packindex"] and doc["packages"] == [expected], doc
    offline = settings(home)
    cmd = [bit, "deps", "--json", *FLAGS]
    if tests:
        assert not json.loads(run(cmd, cwd=project, env=offline).stdout)["packages"]
        cmd.append("--tests")
    graph = run(cmd, cwd=project, env=offline).stdout
    node, = json.loads(graph)["packages"]
    assert all(node[k] == v for k, v in expected.items() if k != "requires"), node
    assert lock.read_bytes() == data
    return data, graph


def compare(bit, previous, root, apps, sites, release):
    assert len({repo.resolve() for pair in sites.values() for repo in pair}) == 6
    outputs = {}
    for site, (index, source) in sites.items():
        for name in ("packstat", "packwhere", "direct", "tests"):
            home = root / site / (name + "-home")
            direct = release["commit"] if name == "direct" else None
            project = consumer(root / site, apps, name, manifest(name, direct=direct))
            routes = {SOURCE: source}
            expected = release
            if direct:
                expected = dict(name="packindex", kind="git", url=SOURCE, ref=direct,
                                objectFormat="sha1", commit=direct, requires=[])
            else:
                routes[INDEX] = index
            pair = locked(bit, project, home, routes, expected)
            assert outputs.setdefault(name, pair) == pair, (site, name)
            offline = settings(home)
            run([bit, "check", *FLAGS], cwd=project, env=offline)
            if previous:
                run([previous, "check", *FLAGS], cwd=project, env=offline)
            if name == "tests":
                for compiler in ([bit, previous] if previous else [bit]):
                    r = run([compiler, "test", *FLAGS, "--jit"], cwd=project, env=offline)
                    assert b"1 passed, 0 failed" in r.stdout, r
            assert (project / "bit.lock").read_bytes() == pair[0]
    print("3 sites x 4 clean resolutions: identical locks and dependency graphs for each consumer")
    print(outputs["packstat"][0].decode().strip())
    if previous:
        print("Previous compiler: formats 1, 2 and 3 checked offline without transport settings")


def replay(bit, root):
    # Both consumers read the same real Git pack index through different replicas.
    data = root / "data"
    data.mkdir()
    index, entries = make_index(data, "sha256", os.environ)
    oid, offset = next(iter(entries.items()))
    for site, name, arg in (("gitee", "packstat", "sha256"), ("gitcode", "packwhere", oid)):
        env = settings(root / site / (name + "-home"))
        for command in commands(bit, root / site / name, data, env, None):
            result = run([*command, arg, index.name], cwd=index.parent, env=env)
            if name == "packstat":
                assert b"objects 24\nwide_offsets 24\n" in result.stdout, result
            else:
                assert result.stdout == index.name.encode() + b"\t" + offset + b"\n", result
    print("Offline JIT and native: packstat counted 24 objects, packwhere matched git show-index")


def sources(bit, root, sites, release):
    # Alias is local. A different index URL, even with a byte-identical
    # snapshot, is a different authority and requires a new lock.
    index, source = sites["github"]
    project = root / "github/packwhere"
    home = root / "github/packwhere-home"
    config, lock = project / "bit.project", project / "bit.lock"
    saved = lock.read_bytes()
    config.write_bytes(manifest(project.name, alias="local").encode())
    run([bit, "lock", "--offline"], cwd=project, env=settings(home))
    assert lock.read_bytes() == saved
    config.write_bytes(manifest(project.name, index=OTHER).encode())
    result = run([bit, "check", *FLAGS], cwd=project, env=settings(home), code=1)
    assert b"is stale" in result.stderr and lock.read_bytes() == saved, result
    # Reuse the same tree under a second canonical origin to isolate URL identity.
    env = settings(home, {OTHER: sites["gitee"][0], SOURCE: source})
    run([bit, "lock"], cwd=project, env=env)
    other = lock.read_bytes()
    assert json.loads(other)["packages"] == [dict(release, registry=OTHER)]
    assert other == saved.replace(INDEX.encode(), OTHER.encode())
    config.write_bytes((f'format = 2; name = "packwhere"; entry = "main.goose";\n'
                        f'registries = [["first", "{INDEX}"], ["second", "{OTHER}"]];\n'
                        'releases = [["packindex", "first", "1.4.0"], ["packindex", "second", "1.4.0"]];\n').encode())
    result = run([bit, "lock"], cwd=project, env=env, code=1)
    assert b"duplicate package" in result.stderr and lock.read_bytes() == other, result
    print("Alias preserved the lock; changing authority required relocking; duplicate name refused")

    damaged = root / "retargeted"
    git(root, "clone", "-q", "--no-local", "--template=", index, damaged)
    record(damaged, "1.4.0", git(source, "rev-parse", "1.6.0"))
    bad = commit(damaged, "Retarget release", root / "packindex")
    try:
        check(damaged, bad, release["indexCommit"], public=True)
    except ValueError as error:
        assert "immutable release" in str(error), error
    else:
        raise AssertionError("index review accepted an immutable release change")
    project = root / "github/packstat"
    lock = project / "bit.lock"
    saved = lock.read_bytes()
    env = settings(root / "wrong-index", {INDEX: damaged, SOURCE: source})
    result = run([bit, "lock", "--update", "packindex"], cwd=project, env=env, code=1)
    assert b"immutable release" in result.stderr and lock.read_bytes() == saved, result

    # A matching tag in the wrong repository must not substitute for the OID.
    git(damaged, "tag", "1.4.0")
    cold = root / "wrong-source"
    env = settings(cold, {SOURCE: damaged})
    result = run([bit, "fetch", "--locked"], cwd=project, env=env, code=1)
    assert release["commit"].encode() in result.stderr and lock.read_bytes() == saved, result
    run([bit, "fetch", "--locked"], cwd=project, env=settings(cold, {SOURCE: sites["gitcode"][1]}))
    run([bit, "check", *FLAGS], cwd=project, env=settings(cold))
    assert lock.read_bytes() == saved
    print("Signed retarget and absent source commit refused; retry from a complete replica passed")


def versions_and_withdrawal(bit, root, apps, sites, release, versions):
    index, source = sites["github"]
    project = root / "github/packstat"
    home = root / "github/packstat-home"
    config, lock = project / "bit.project", project / "bit.lock"
    saved = lock.read_bytes()
    exact = config.read_bytes()
    for constraint, version in (("~1.4.0", "1.4.2"), ("^1.4.0", "1.6.0")):
        client = consumer(root / version, apps, project.name, manifest(project.name, version=constraint))
        expected = dict(release, version=version, commit=versions[version])
        idx, src = sites["gitee"]
        locked(bit, client, root / version / "home", {INDEX: idx, SOURCE: src}, expected)
    config.write_bytes(manifest(project.name, version="^1.4.0").encode())
    run([bit, "lock", "--offline"], cwd=project, env=settings(home))
    assert lock.read_bytes() == saved
    env = settings(home, {INDEX: index, SOURCE: source})
    broken = run([bit, "upgrade", "packindex"], cwd=project, env=env, code=1)
    for token in (b'release "1.6.0"', b"check: passed", b"build: passed",
                  b"test jit: failed", b"test native: failed"):
        assert token in broken.stdout, broken
    assert broken.stderr.count(b"FAIL tests/width_test.goose (exit 1)") == 2, broken
    assert b"--apply" not in broken.stdout and lock.read_bytes() == saved
    config.write_bytes(exact)
    print("Exact 1.4.0 retained; fresh ~ and ^ chose 1.4.2 and 1.6.0; incompatible preview refused")

    marker = index / "yanked/packindex/1.4.0.json"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b'{"name":"packindex","version":"1.4.0"}\n')
    tip = commit(index, "Withdraw packindex 1.4.0", root / "packindex")
    assert check(index, tip, release["indexCommit"], public=True) == (3, 1)
    for mirror, _ in (sites["gitee"], sites["gitcode"]):
        assert git(mirror, "rev-parse", "HEAD") == release["indexCommit"] != tip
    fresh = consumer(root / "fresh", apps, project.name, exact.decode())
    # An exact request must fail on the index alone, before reading any source.
    cold = settings(root / "fresh-home", {INDEX: index})
    for client, flags, scope in ((fresh, [], cold), (project, ["--update", "packindex"], env)):
        result = run([bit, "lock", *flags], cwd=client, env=scope, code=1)
        assert b"was withdrawn at " + tip.encode() in result.stderr, result
    assert not (fresh / "bit.lock").exists() and lock.read_bytes() == saved
    # Neither the withdrawn index nor either stale index is available for this fetch.
    new = root / "after-withdrawal"
    run([bit, "fetch", "--locked"], cwd=project, env=settings(new, {SOURCE: sites["gitee"][1]}))
    offline = settings(new)
    run([bit, "build", *FLAGS, "-o", root / ("rebuilt" + bit.suffix)], cwd=project, env=offline)
    run([bit, "test", *FLAGS, "--jit"], cwd=project, env=offline)
    assert lock.read_bytes() == saved
    print("After withdrawal: fresh exact and update refused; cold source-only fetch and offline rebuild passed")


def exercise(bit, root, previous):
    apps = root / "projects"
    setup(bit, apps)
    source = apps / "packindex"
    index, tip, versions = publish(root, source)
    release = dict(name="packindex", kind="release", registry=INDEX, indexCommit=tip, version="1.4.0",
                   url=SOURCE, objectFormat="sha1", commit=versions["1.4.0"], requires=[])
    sites = {"github": (index, source)}
    for name in ("gitee", "gitcode"):
        sites[name] = (replica(index, root / (name + "-index.git")),
                       replica(source, root / (name + "-source.git")))
    compare(bit, previous, root, apps, sites, release)
    replay(bit, root)
    sources(bit, root, sites, release)
    versions_and_withdrawal(bit, root, apps, sites, release, versions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--previous-exe", type=Path, help="previous accepted compiler for offline replay")
    args = parser.parse_args()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "GOOSE_", "SUNBIT_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_DATE="2026-12-14T00:00:00Z",
               GIT_COMMITTER_DATE="2026-12-14T00:00:00Z")
    with TemporaryDirectory(prefix="sunbit mirror ") as tmp, patch.dict(os.environ, env, clear=True):
        bit = args.exe.resolve(strict=True)
        previous = args.previous_exe.resolve(strict=True) if args.previous_exe else None
        if previous and filecmp.cmp(bit, previous, shallow=False):
            parser.error("--previous-exe must supply a different compiler build")
        exercise(bit, Path(tmp).resolve(), previous)
